# Part of the o.s.admin add-ons.
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

from odoo.addons.web.controllers.utils import clean_action


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    # Set the first time the Productenmatrix is rendered for this picking (see
    # report.bab_stock_delivery.report_deliveryslip_matrix._get_report_values).
    # Used to warn before a reprint. copy=False so a duplicated transfer starts
    # "not yet printed" -- and so does a backorder: BAB receives and confirms per
    # product, so nearly every transfer spawns backorders, and each of those
    # carries its own goods that need their own slip.
    # On a receipt that prints the slips of its pick transfers, the same flag
    # says those slips were printed (see _print_matrix_after_receipt), and only
    # then; the "Slips to print" counter on the Inventory Overview counts the
    # done receipts that still lack it.
    matrix_printed = fields.Boolean(
        string="Productenmatrix printed", default=False, copy=False, readonly=True)
    # On a done receipt that prints the slips: what its last slips run put on
    # paper, so unticking "Slips printed" takes exactly that back off (Els,
    # 27/11). {'moves': {pick move id: quantity added}, 'receipt_ids': [the
    # receipts that run marked printed]}. The same dict sits on every receipt of
    # the run: they were printed together, so they are released together.
    matrix_slips_undo = fields.Json(copy=False, readonly=True)
    # Ids of the slip actions that do not fit this transfer, left out of its gear
    # menu by the bab_matrix_picking_form view: "* Productenmatrix (briefjes)"
    # only fits a pick, "* Briefjes van de pickbonnen" only a done receipt that
    # prints the slips.
    matrix_hidden_action_ids = fields.Json(compute='_compute_matrix_hidden_action_ids')
    # On a done receipt: the open pick batches holding a reservation of the
    # received variants, behind a smart button.
    matrix_pick_batch_count = fields.Integer(
        string="Pick batches", compute='_compute_matrix_pick_batch_count')
    picking_type_auto_print_matrix_after_receipt = fields.Boolean(
        related='picking_type_id.auto_print_matrix_after_receipt')

    @api.depends('picking_type_id', 'state')
    def _compute_matrix_hidden_action_ids(self):
        pick_action = self.env.ref('bab_stock_delivery.action_print_matrix_server', raise_if_not_found=False)
        receipt_action = self.env.ref('bab_stock_delivery.action_print_matrix_slips_server', raise_if_not_found=False)
        for picking in self:
            picking_type = picking.picking_type_id
            hidden = []
            if pick_action and (not picking_type or picking_type != picking_type.warehouse_id.pick_type_id):
                hidden.append(pick_action.id)
            if receipt_action and not (
                    picking.state == 'done'
                    and picking_type.code == 'incoming'
                    and picking_type.auto_print_matrix_after_receipt):
                hidden.append(receipt_action.id)
            picking.matrix_hidden_action_ids = hidden

    def action_print_matrix(self):
        """Print the Productenmatrix, asking to confirm a reprint.

        Entry point of the "* Productenmatrix" Action-menu server action (works on
        a single delivery and on a multi-selection from the list). For any picking
        already printed once we open a confirmation wizard instead of printing
        straight away; the wizard re-calls this with ``matrix_reprint_confirmed``
        so the second pass goes through. The guard on which transfers may be
        printed (the warehouse's pick step, done) lives in the report's
        _get_report_values, which also flips ``matrix_printed``.
        """
        report = self.env.ref('bab_stock_delivery.action_report_delivery_matrix')
        already_printed = self.filtered('matrix_printed')
        if already_printed and not self.env.context.get('matrix_reprint_confirmed'):
            return self._open_matrix_reprint_confirm()
        return report.report_action(self)

    def _open_matrix_reprint_confirm(self):
        """The dialog asking whether to print again what was already printed."""
        return {
            'type': 'ir.actions.act_window',
            'name': _("Print again?"),
            'res_model': 'bab.matrix.reprint.confirm',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_picking_ids': [(6, 0, self.ids)],
            },
        }

    def _is_matrix_slip_receipt(self):
        """True for a done receipt whose operation type prints the slips of its picks."""
        self.ensure_one()
        return (self.state == 'done'
                and self.picking_type_id.code == 'incoming'
                and self.picking_type_id.auto_print_matrix_after_receipt)

    def _get_matrix_pick_batches(self):
        """Open batches of the picks that reserved something of the received variants."""
        self.ensure_one()
        if not self._is_matrix_slip_receipt():
            return self.env['stock.picking.batch']
        picks = self._get_fed_picks(self._get_received_products())
        return picks.batch_id.filtered(lambda b: b.state not in ('done', 'cancel'))

    @api.depends('state', 'picking_type_id.auto_print_matrix_after_receipt')
    def _compute_matrix_pick_batch_count(self):
        # Only the receipts that print the slips search their picks: the form of
        # any other transfer (and every receipt where the box is off) runs no
        # query for this button.
        receipts = self.filtered(lambda p: p.id and p._is_matrix_slip_receipt())
        (self - receipts).matrix_pick_batch_count = 0
        for receipt in receipts:
            receipt.matrix_pick_batch_count = len(receipt._get_matrix_pick_batches())

    def action_open_matrix_pick_batches(self):
        """The pick batches holding reservations of what this receipt brought in."""
        self.ensure_one()
        batches = self._get_matrix_pick_batches()
        # A window action of its own, not stock_picking_batch_action: the default
        # favourite on that action (Lucati: grouped by operation type) would
        # also apply here, while these batches are all pick batches.
        action = {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking.batch',
            'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': [('id', 'in', batches.ids)],
            'context': {'create': False},
            'name': _("Pick batches of %s", self.name),
        }
        if len(batches) == 1:
            action.update({'view_mode': 'form', 'views': [(False, 'form')], 'res_id': batches.id})
        return action

    def action_open_received_quants(self):
        """Stock of the received products, from a done receipt.

        Opens the same list as the "On Hand" button of a product (or Inventory >
        Reporting > Locations searched on the product), so the reservations of
        what just came in can be moved between customers through the
        "Reserved Moves" button of stock_quant_reservation_info.
        """
        self.ensure_one()
        return self.move_ids.filtered(
            lambda m: m.state == 'done' and m.quantity
        ).product_id.action_open_quants()

    def _action_done(self):
        """Record how much of each receipt went to the customers' picks.

        Validating a receipt reserves the waiting picks (_trigger_assign inside
        super). The rise of their reservations is what this receipt supplied; it
        is stored on the receipt moves for the reservation overview.
        """
        receipts = self.filtered(lambda p: (
            p.picking_type_id.code == 'incoming'
            and p.picking_type_id.auto_print_matrix_after_receipt))
        if not receipts:
            return super()._action_done()
        products = receipts.move_ids.filtered(
            lambda m: m.state not in ('done', 'cancel') and m.quantity).product_id
        before = receipts._get_pick_reserved_per_product(products)
        res = super()._action_done()
        after = receipts._get_pick_reserved_per_product(products)
        for product in products:
            rest = after.get(product.id, 0) - before.get(product.id, 0)
            for move in receipts.move_ids.filtered(
                    lambda m: m.state == 'done' and m.product_id == product):
                move.matrix_reserved_qty = max(min(rest, move.quantity), 0)
                rest -= move.matrix_reserved_qty
        return res

    def _get_pick_reserved_per_product(self, products):
        """{product id: reserved quantity} on the open picks of these receipts' warehouses."""
        pick_types = self.picking_type_id.warehouse_id.pick_type_id
        if not products or not pick_types:
            return {}
        groups = self.env['stock.move']._read_group([
            ('picking_type_id', 'in', pick_types.ids),
            ('product_id', 'in', products.ids),
            ('state', 'not in', ('draft', 'done', 'cancel')),
        ], ['product_id'], ['quantity:sum'])
        return {product.id: quantity for product, quantity in groups}

    def button_validate(self):
        # The reservation overview printed at validation goes through Odoo's
        # do_multi_print, which ends by reloading the whole page from its URL;
        # that rebuilds the breadcrumbs with an extra "To Do" crumb. Reloading
        # only the receipt keeps them as they were.
        res = super().button_validate()
        if (isinstance(res, dict) and res.get('tag') == 'do_multi_print'
                and not res['params'].get('anotherAction')
                and self.filtered(lambda p: p.state == 'done' and p._is_matrix_slip_receipt())):
            res['params']['anotherAction'] = {'type': 'ir.actions.client', 'tag': 'soft_reload'}
        return res

    def _get_autoprint_report_actions(self):
        # Called by button_validate right after _action_done, i.e. after the
        # receipt reserved the waiting picks (_trigger_assign), so the
        # reservations the slips show are already there.
        report_actions = super()._get_autoprint_report_actions()
        receipts = self.filtered(
            lambda p: p.state == 'done'
            and p.picking_type_id.code == 'incoming'
            and p.picking_type_id.auto_print_matrix_after_receipt
        )
        # First the overview of the reservations, so they can still be moved
        # between customers; the slips follow with "* Briefjes van de pickbonnen".
        action = receipts and receipts._print_reservation_matrix_after_receipt()
        if action:
            report_actions.append(action)
        return report_actions

    def _get_received_products(self):
        """The variants of hoofdproducten (templates with variants) these receipts
        brought in. The reports after a receipt cover only these variants: a
        colour or size that did not come in has nothing new to act on."""
        return self.move_ids.filtered(
            lambda m: m.state == 'done' and m.quantity
        ).product_id.filtered(lambda p: p.product_tmpl_id.product_variant_count > 1)

    def _get_fed_picks(self, products, reserved_only=True):
        """Open pick transfers of these receipts' warehouses that hold the variants.

        With ``reserved_only`` only the picks that got something reserved (the
        ones that need a slip); without, also the picks still waiting, whose
        shortage the reservation overview has to show.
        """
        pick_types = self.picking_type_id.warehouse_id.pick_type_id
        if not products or not pick_types:
            return self.browse()
        move_domain = [
            ('product_id', 'in', products.ids),
            ('state', 'not in', ('done', 'cancel')),
        ]
        if reserved_only:
            move_domain.append(('quantity', '>', 0))
        return self.search([
            ('picking_type_id', 'in', pick_types.ids),
            ('state', 'not in', ('draft', 'done', 'cancel')),
            ('move_ids', 'any', move_domain),
        ])

    def _get_picks_with_slip_changes(self, products):
        """Open picks whose reservation of these variants differs from their slips.

        A pick that got more since its last slip (a new receipt, a reservation
        moved to it) or less (a reservation moved away) needs a new slip.
        """
        picks = self._get_fed_picks(products, reserved_only=False)
        return picks.filtered(lambda pick: any(
            float_compare(move.quantity, move.matrix_printed_qty,
                          precision_rounding=move.product_uom.rounding)
            for move in pick._get_matrix_slip_moves(products)))

    def action_print_matrix_slips(self):
        """Entry point of the "* Briefjes van de pickbonnen" action on a done receipt.

        Prints the slips once the reservations shown by the overview printed at
        validation have been checked (and moved where needed). Can be repeated:
        every run adds a new PDF to the chatters, the earlier ones stay.
        """
        receipts = self.filtered(lambda p: p._is_matrix_slip_receipt())
        if receipts != self:
            raise UserError(_(
                "The slips can only be printed from a done receipt whose operation type prints them:\n%s",
                "\n".join((self - receipts).mapped('name')),
            ))
        action = receipts._print_matrix_after_receipt()
        if action:
            return action
        # Run before: the PDF of that run sits on the receipt. A new run only
        # prints what changed since, and nothing did.
        if receipts.filtered('matrix_printed'):
            raise UserError(_(
                "No reservation of the received products changed since the previous slips of %s. "
                "Those slips are in the chatter of the receipt as a PDF. To print them again as "
                "if for the first time, untick \"Slips printed\" first.",
                ", ".join(receipts.mapped('name'))))
        # Reserved, but already on the slips of another receipt (e.g. a later
        # backorder of the same order printed them): nothing left to print.
        products = receipts._get_received_products()
        if receipts._get_fed_picks(products):
            receipts._mark_slips_printed_elsewhere()
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'type': 'info',
                    'message': _("The reservations of the received products are already on earlier slips."),
                    'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
                },
            }
        return receipts._print_no_matrix_slips()

    def _mark_slips_printed_elsewhere(self):
        """Done receipts whose reservations went on the slips of another receipt."""
        for receipt in self:
            receipt.message_post(body=_(
                "Productenmatrix (briefjes): the reservations of the received products are already on earlier slips"))
        self.write({'matrix_printed': True, 'matrix_slips_undo': {'moves': {}, 'receipt_ids': self.ids}})

    def write(self, vals):
        # "Slips printed" unticked on a receipt: take its last run back off the
        # paper first, so the next run prints those slips as if for the first time.
        if vals.get('matrix_printed') is False:
            self.filtered(lambda p: p.matrix_printed and p._is_matrix_slip_receipt())._undo_matrix_slips()
        return super().write(vals)

    def _undo_matrix_slips(self):
        """Take the last slips run of these receipts back off the paper.

        Subtracts what that run added on each pick move, never below zero, so a
        later run of another receipt on the same variants stays on paper. The
        other receipts of the run are released too; the PDFs stay in the chatters.
        """
        missing = self.filtered(lambda r: not r.matrix_slips_undo)
        if missing:
            raise UserError(_(
                "The slips of %s were printed before unticking was possible: there is no record "
                "of what they put on paper, so they cannot be released.",
                ", ".join(missing.mapped('name'))))
        receipts = self
        added = {}
        for undo in {repr(r.matrix_slips_undo): r.matrix_slips_undo for r in self}.values():
            receipts |= self.browse(undo['receipt_ids']).exists()
            for move_id, qty in undo['moves'].items():
                added[int(move_id)] = added.get(int(move_id), 0) + qty
        moves = self.env['stock.move'].browse(list(added)).exists().filtered(
            lambda m: m.state not in ('done', 'cancel'))
        for move in moves:
            move.matrix_printed_qty = max(move.matrix_printed_qty - added[move.id], 0)
        for receipt in receipts:
            receipt.message_post(body=_(
                "Productenmatrix (briefjes): released, the next run prints these slips again"))
        # Through super(): this write must not undo once more.
        super(StockPicking, receipts).write({'matrix_printed': False, 'matrix_slips_undo': False})

    def _get_backorder_chain(self):
        """The receipt with all its backorders and the transfers they came from."""
        chain = self
        todo = self
        while todo:
            todo = (todo.backorder_id | todo.backorder_ids) - chain
            chain |= todo
        return chain

    def _print_no_matrix_slips(self):
        """The slips run of receipts that fed no pick: an empty PDF.

        Hilde still printed, so the receipts get their PDF in the chatter (it
        says no pick got anything) and leave "Slips to print" like any other.
        """
        report = self.env.ref('bab_stock_delivery.action_report_delivery_matrix')
        picks = self.browse()
        data = {'matrix_product_ids': self._get_received_products().ids}
        pdf = self.env['ir.actions.report'].with_context(force_report_rendering=True)._render_qweb_pdf(
            report, res_ids=picks.ids, data=data)[0]
        messages = self.env['mail.message']
        for receipt in self:
            messages |= receipt.message_post(
                body=_("Productenmatrix (briefjes): no pick transfer has anything reserved"),
                attachments=[("Briefjes - %s.pdf" % receipt.name.replace('/', '-'), pdf)],
            )
        self.write({'matrix_printed': True, 'matrix_slips_undo': {'moves': {}, 'receipt_ids': self.ids}})
        # Download the stored PDF, not the report: a report action without picks
        # keeps the receipts as active_ids, and the report would refuse those.
        return self._download_slips_attachment(messages)

    @api.model
    def _download_slips_attachment(self, messages):
        """Download the slips PDF stored with these chatter messages, then
        reload the receipt so "Slips printed" shows without a refresh (see
        static/src/download_and_reload)."""
        return {
            'type': 'ir.actions.client',
            'tag': 'bab_download_and_reload',
            'params': {'url': '/web/content/%s?download=true' % messages.attachment_ids[:1].id},
        }

    def _get_matrix_report_pickings(self):
        """The transfers a reservation report covers when printed from Print.

        Printed on done receipts that print the slips of their picks, the
        reports would read the receipt's own moves (received quantities, no
        customers). Like the overview printed at validation, they then cover the
        open picks holding the received hoofdproducten instead, limited to those
        hoofdproducten. Any other selection, one mixing receipts with other
        transfers, or receipts of a type without the box (Vasa: r is only
        measured with the box on) is left as is.
        """
        receipts = self.filtered(lambda p: p._is_matrix_slip_receipt())
        if not self or receipts != self:
            return self
        products = receipts._get_received_products()
        picks = receipts._get_fed_picks(products, reserved_only=False)
        return picks.with_context(matrix_product_ids=products.ids, matrix_receipt_ids=receipts.ids)

    def _print_reservation_matrix_after_receipt(self):
        """Overview of the reservations of the hoofdproducten these receipts brought in.

        Covers every open pick holding one of those hoofdproducten, reserved or
        still waiting, so a shortage next to a surplus shows what to move. The
        receipt keeps the PDF in its chatter: it is a snapshot of the moment of
        validation.
        """
        products = self._get_received_products()
        picks = self._get_fed_picks(products, reserved_only=False)
        if not picks:
            return False
        data = {'matrix_product_ids': products.ids, 'matrix_receipt_ids': self.ids}
        report = self.env.ref('bab_stock_delivery.action_report_reservation_matrix')
        Report = self.env['ir.actions.report'].with_context(force_report_rendering=True)
        pdf = Report._render_qweb_pdf(report, res_ids=picks.ids, data=data)[0]
        # The detail per colour and customer goes along in the chatter, showing
        # how the receipt was spread over the customers; only the overview
        # itself opens.
        detail_pdf = Report._render_qweb_pdf(
            self.env.ref('bab_stock_delivery.action_report_product_overview'),
            res_ids=picks.ids, data=data)[0]
        for receipt in self:
            name = receipt.name.replace('/', '-')
            receipt.message_post(
                body=_("Productenmatrix met reservaties of %s pick transfers", len(picks)),
                attachments=[
                    ("Reservaties - %s.pdf" % name, pdf),
                    ("Reservaties per kleur en klant - %s.pdf" % name, detail_pdf),
                ],
            )
        action = report.report_action(picks, data=data, config=False)
        clean_action(action, self.env)
        return action

    def _print_matrix_after_receipt(self):
        """Slips of the picks fed by these validated receipts.

        Every pick of the receipts' warehouses with something reserved of a
        received hoofdproduct gets a slip limited to those hoofdproducten. Each
        slip is stored as a PDF in the chatter of its pick, so a lost slip is
        reprinted from there and earlier versions stay available. The receipt
        keeps the combined PDF of all its slips, and the return value prints them
        in one go, grouped per hoofdproduct.

        Each slip prints what changed since the previous slips of its pick (see
        _get_matrix_slip_quantities), so a second receipt of the same variant
        only adds what it brought in.
        """
        products = self._get_received_products()
        picks = self._get_picks_with_slip_changes(products)
        if not picks:
            return False
        # matrix_slip_changes: print what changed since the previous slips, see
        # _get_matrix_slip_quantities.
        data = {'matrix_product_ids': products.ids, 'matrix_slip_changes': True}
        report = self.env.ref('bab_stock_delivery.action_report_delivery_matrix')
        receipt_names = ", ".join(self.mapped('name'))
        # One wkhtmltopdf run for all picks, split per pick by Odoo itself (see the
        # split_per_picking branch of the report template).
        Report = self.env['ir.actions.report'].with_context(force_report_rendering=True)
        streams = Report._render_qweb_pdf_prepare_streams(
            report, dict(data, matrix_split_per_picking=True), res_ids=picks.ids)
        for pick in picks:
            stream = streams.get(pick.id, {}).get('stream')
            if stream:
                pdf = stream.getvalue()
            else:
                # Odoo could not split (no headings found): render this pick
                # alone. Only then: normally the split above is the one run.
                pdf = Report._render_qweb_pdf(report, res_ids=pick.ids, data=data)[0]
            pick.message_post(
                body=_("Productenmatrix (briefjes) after receipt %s", receipt_names),
                attachments=[(
                    "%s - %s.pdf" % (pick.name.replace('/', '-'), receipt_names.replace('/', '-')),
                    pdf,
                )],
            )
        # The receipt keeps the combined PDF too (all slips of this receipt, as
        # printed), so a whole delivery's slips can be found again in one place.
        # A second render on purpose: the combined PDF is grouped per
        # hoofdproduct across the picks, the split one above per pick.
        combined_pdf = Report._render_qweb_pdf(report, res_ids=picks.ids, data=data)[0]
        messages = self.env['mail.message']
        for receipt in self:
            messages |= receipt.message_post(
                body=_("Productenmatrix (briefjes) of %s pick transfers", len(picks)),
                attachments=[("Briefjes - %s.pdf" % receipt.name.replace('/', '-'), combined_pdf)],
            )
        self.matrix_printed = True
        # The other receipts of the same order chain (a receipt and its
        # backorders) that waited for their slips: this run printed what they
        # reserved too, so they no longer belong under "Slips to print".
        waiting = self._get_backorder_chain().filtered(lambda r: (
            r not in self and r.state == 'done' and not r.matrix_printed
            and r.picking_type_id == self[:1].picking_type_id))
        # Now on paper: the next run prints only what changes from here. One
        # write per quantity, not one per move.
        printed_moves = picks.move_ids.filtered(
            lambda m: m.state != 'cancel' and m.product_id in products)
        # What this run adds to the paper, kept for unticking "Slips printed".
        added = {
            str(move.id): move.quantity - move.matrix_printed_qty
            for move in printed_moves
            if float_compare(move.quantity, move.matrix_printed_qty,
                             precision_rounding=move.product_uom.rounding)
        }
        for quantity, moves in printed_moves.grouped('quantity').items():
            moves.matrix_printed_qty = quantity
        released = self
        for receipt in waiting:
            if not receipt._get_picks_with_slip_changes(receipt._get_received_products()):
                receipt.message_post(body=_(
                    "Productenmatrix (briefjes): printed with %s", ", ".join(self.mapped('name'))))
                receipt.matrix_printed = True
                released |= receipt
        released.matrix_slips_undo = {'moves': added, 'receipt_ids': released.ids}
        # Download the stored PDF, not the report: rendered again it would show
        # the differences with what was just printed, i.e. nothing.
        return self._download_slips_attachment(messages)

    def _split_size_colour(self, template, ptavs):
        """Split a variant's attribute values into its size (maat) and its colour.

        The first attribute line is the size (maat) by BAB convention (see the
        T-shirt template: line 1 = Maat, line 2 = Kleur); its value is the matrix
        column, every other value forms the colour group (the matrix row).
        Returns (size_ptav, colour_ptavs) or (None, None) when the product has no
        size attribute. Shared by both matrix reports.
        """
        attribute_lines = template.valid_product_template_attribute_line_ids
        if not attribute_lines:
            return None, None
        size_ptav = ptavs.filtered(
            lambda v: v.attribute_line_id == attribute_lines[0])
        if not size_ptav:
            return None, None
        return size_ptav, ptavs - size_ptav

    def _get_reservation_matrix_blocks(self):
        """Per hoofdproduct a kleur×maat matrix of reservation figures.

        Backs the "Productenmatrix met reservaties" report. Across the selected
        transfers (``self``) it buckets every move by product template, with the
        colour (all attributes except the size) as the ROW and the size (maat --
        the first attribute line by BAB convention) as the COLUMN, so there is one
        grid per hoofdproduct just like the "* Productenmatrix" slip -- but here
        aggregated over all customers instead of the sales-order grid.

        Per template+colour+size variant it gathers, from the selected transfers'
        moves and the variant's live stock:

          * received : Σ qty already received on the purchase orders still running
          * reserved : Σ reserved qty on the selected transfers (move.quantity)
          * demand   : Σ demand qty on the selected transfers (move.product_uom_qty)
          * free     : the variant's free-to-use stock (product.product.free_qty)
          * incoming : the variant's forecasted inbound (product.product.incoming_qty)

        From these the report shows, per cell, four figures:
          0. received so far on the purchase orders still running (o, black);
          1. reserved (r, black);
          2. ONE signed figure (s) -- a shortage ``-(demand - reserved)`` (red) when
             the demand is not fully reserved, otherwise a surplus ``+free`` (green).
             Shortage and surplus never appear together: as soon as anything is
             short the surplus is suppressed, so the two are mutually exclusive by
             construction (matching "het ene is altijd 0 als het andere er is");
          3. the incoming quantity (i, blue).

        A colour (kleur) row for which nothing was received is dropped: when no
        size of that colour has an "ontvangen" (received) quantity there is no
        receipt to act on, so the row is left off the slip. This rests on the o
        figure counting every batch that came in (see below): miss one and a
        colour that IS in the warehouse silently drops off the slip.

        Only hoofdproducten with an actual reservation are listed: a block where
        nothing is reserved anywhere (e.g. make-to-order products not yet received,
        whose moves stay "waiting" with quantity 0) is dropped, since a reservation
        slip has nothing to act on for it.

        Returns one block per reserved hoofdproduct, sorted by product:
            {'template',
             'sizes': [{'name'} per size column (maat)],
             'rows':  [{'colour_name',
                        'cells': [cell-or-None per size]}]}
        where a cell is {'reserved', 'shortage', 'surplus', 'incoming'} and None
        marks a colour/size combination that is not on any selected transfer.
        """
        Ptav = self.env['product.template.attribute.value']

        # template.id -> {'template', 'sizes' (seen size ptavs), 'rows'}; each row
        # is keyed by its colour ptav ids and collects one cell per size.
        buckets = {}
        # The overview printed after a receipt only covers that receipt's
        # variants (see _print_reservation_matrix_after_receipt).
        product_filter = self.env.context.get('matrix_product_ids')
        receipt_ids = self.env.context.get('matrix_receipt_ids')
        # Printed for a receipt, every variant on its purchase order of a
        # hoofdproduct it brought in counts too, also a size that did not come
        # in: it gets its column with received left empty and the other figures
        # as for every size, so a short delivery shows and what is still to
        # come (i) stays visible.
        ordered_variants = self.env['product.product']
        if receipt_ids and product_filter:
            received_templates = self.env['product.product'].browse(product_filter).product_tmpl_id
            ordered_variants = self.browse(receipt_ids).move_ids.purchase_line_id.order_id.order_line.filtered(
                lambda line: line.state != 'cancel' and line.product_qty
                and line.product_id.product_tmpl_id in received_templates).product_id
        moves = self.move_ids
        if ordered_variants:
            # A pick that only waits for sizes that did not come in holds none of
            # the received variants, so it is not among the selected transfers:
            # add it, or the shortage of those sizes would come out too small.
            receipts = self.browse(receipt_ids)
            moves |= (receipts._get_fed_picks(ordered_variants, reserved_only=False) - self).move_ids
        for move in moves:
            if move.state == 'cancel':
                continue
            if product_filter and move.product_id.id not in product_filter \
                    and move.product_id not in ordered_variants:
                continue
            variant = move.product_id
            template = variant.product_tmpl_id
            size_ptav, colour_ptavs = self._split_size_colour(
                template, variant.product_template_attribute_value_ids)
            if not size_ptav:
                continue
            bucket = buckets.setdefault(template.id, {
                'template': template, 'sizes': Ptav, 'rows': {}})
            bucket['sizes'] |= size_ptav
            row = bucket['rows'].setdefault(tuple(colour_ptavs.ids), {
                'colour_ptavs': colour_ptavs, 'cells': {}})
            cell = row['cells'].setdefault(size_ptav.id, {
                'variant': variant, 'reserved': 0, 'demand': 0})
            cell['reserved'] += move.quantity
            cell['demand'] += move.product_uom_qty

        # An ordered size that no selected transfer holds still gets its cell
        # (no demand, nothing reserved), in the colours already on the overview.
        for variant in ordered_variants:
            bucket = buckets.get(variant.product_tmpl_id.id)
            if not bucket:
                continue
            size_ptav, colour_ptavs = self._split_size_colour(
                bucket['template'], variant.product_template_attribute_value_ids)
            row = size_ptav and bucket['rows'].get(tuple(colour_ptavs.ids))
            if not row:
                continue
            bucket['sizes'] |= size_ptav
            row['cells'].setdefault(size_ptav.id, {
                'variant': variant, 'reserved': 0, 'demand': 0})

        # Warm the free/incoming stock caches for every variant in one batch so the
        # per-cell reads below don't each trigger a separate stock compute.
        variants = self.env['product.product'].browse(list({
            cell['variant'].id
            for b in buckets.values() for r in b['rows'].values()
            for cell in r['cells'].values()
        }))
        variants.mapped('free_qty')
        variants.mapped('incoming_qty')

        # Quantity already received of the supply that is still running ("ontvangen",
        # the o-line): NOT the last receipt in isolation, but everything that has
        # come in so far. So it pairs with the i-line: o is what arrived, i is what
        # is still to come.
        #
        # The supply is anchored on the PURCHASE ORDER, not on the move chain. A
        # chain does exist (receipt -> ... -> delivery) but it does not survive:
        # when a receipt is partially validated, stock.move._prepare_move_split_vals
        # copies only the destinations that are not done or cancelled onto the
        # backorder. A big order delivered in batches over months therefore loses
        # its links exactly for the goods that already went out -- which is the
        # history the o-line has to show. The purchase order keeps every one of its
        # receipts together regardless of what happened downstream.
        #
        # Orders that are NOT fully received count: those are the ones still being
        # delivered. A variant can sit on several of them at once (a re-order while
        # the first is still coming in) and then they add up, so a partly delivered
        # order does not drop out of sight.
        #
        # ON TOP of those comes the LAST fully received order. "Fully received"
        # means the supplier is done, not that the goods are gone: they are sitting
        # in the warehouse waiting to be handed out, which is exactly what this slip
        # is for. It is added, not used as a fallback for variants without a running
        # order -- a re-order placed while an earlier batch was still coming in
        # leaves the variant with BOTH, and then the goods that actually arrived sit
        # on the completed one while the open re-order stands at 0 received.
        # Older completed orders stay out: their goods have long been handed out.
        #
        # qty_received is the line's own "already received" figure, converted to the
        # product's UoM since the report counts in product units.
        # Printed for a receipt (at validation or from Print on it) only that
        # receipt counts: o is what it brought in, r how much of it was reserved
        # for the customers at validation (stock.move.matrix_reserved_qty).
        purchase_lines = self.env['purchase.order.line'] if receipt_ids else self.env['purchase.order.line'].search([
            ('product_id', 'in', variants.ids),
            ('state', 'in', ('purchase', 'done')),
        ])
        received = {}
        completed = {}
        for line in purchase_lines:
            quantity = line.product_uom._compute_quantity(
                line.qty_received, line.product_id.uom_id)
            product_id = line.product_id.id
            if float_compare(line.qty_received, line.product_qty,
                             precision_rounding=line.product_uom.rounding) < 0:
                received[product_id] = received.get(product_id, 0) + quantity
            else:
                per_order = completed.setdefault(product_id, {})
                per_order[line.order_id] = per_order.get(line.order_id, 0) + quantity

        for product_id, per_order in completed.items():
            # The last fully received order is ADDED to whatever the running orders
            # brought in, never used as a mere fallback. A variant sits on both at
            # once as soon as it is re-ordered while an earlier batch is being
            # delivered: the earlier order completes (its goods are in the
            # warehouse) while the re-order is still open at 0 received. Counting
            # only the running one then reports o = 0 for goods that are physically
            # there, reserved on the transfer and already on the briefjes -- and the
            # row rule above then drops the colour off this slip entirely.
            last_order = max(per_order, key=lambda order: (order.date_order, order.id))
            received[product_id] = received.get(product_id, 0) + per_order[last_order]
        reserved_from_receipt = {}
        if receipt_ids:
            for move in self.browse(receipt_ids).move_ids.filtered(lambda m: m.state == 'done'):
                received[move.product_id.id] = received.get(move.product_id.id, 0) + move.quantity
                reserved_from_receipt[move.product_id.id] = \
                    reserved_from_receipt.get(move.product_id.id, 0) + move.matrix_reserved_qty

        blocks = []
        for bucket in buckets.values():
            template = bucket['template']
            # Columns: only sizes that occur on the transfers (for a receipt also
            # on its purchase order, see ordered_variants), kept in the
            # template's own size order (the size attribute's value sequence).
            size_line = template.valid_product_template_attribute_line_ids[0]
            ordered_sizes = size_line.product_template_value_ids._only_active()
            sizes = [s for s in ordered_sizes if s in bucket['sizes']]
            size_headers = [{'name': s.name} for s in sizes]
            rows = []
            for row in bucket['rows'].values():
                cells = []
                for s in sizes:
                    cell = row['cells'].get(s.id)
                    if not cell:
                        # This colour was not ordered in this size on the
                        # selected transfers -> empty matrix cell.
                        cells.append(None)
                        continue
                    reserved = cell['reserved']
                    shortage = max(cell['demand'] - reserved, 0)
                    variant = cell['variant']
                    # Surplus (free stock) only when the demand is fully reserved;
                    # while anything is short the cell shows the shortage instead,
                    # so shortage and surplus are never both non-zero.
                    surplus = variant.free_qty if not shortage else 0
                    cells.append({
                        'received': received.get(variant.id, 0),
                        'reserved': reserved_from_receipt.get(variant.id, 0) if receipt_ids else reserved,
                        'shortage': shortage,
                        'surplus': surplus if surplus > 0 else 0,
                        'incoming': variant.incoming_qty,
                    })
                # Drop a colour row for which nothing was received: when no size of
                # this kleur has an "ontvangen" quantity (received == 0 everywhere)
                # there is no receipt to act on, so the row is left off the slip.
                if not any(cell and cell['received'] for cell in cells):
                    continue
                rows.append({
                    'colour_name': ' • '.join(row['colour_ptavs'].mapped('name')),
                    'cells': cells,
                })
            # A hoofdproduct is only listed once something is actually reserved on
            # it. Make-to-order products that are not yet received cannot be
            # reserved (their moves stay "waiting" with quantity 0), so a block
            # with nothing reserved anywhere is not yet actionable on a
            # reservation slip and is dropped -- which is also why the remaining
            # blocks no longer show incoming merely echoing an ordered-but-not-
            # reserved quantity.
            # For a receipt the block stays as long as it brought something in
            # (the rows above), even when its reservations are all on slips.
            if not receipt_ids and not any(
                    cell and cell['reserved'] for row in rows for cell in row['cells']):
                continue
            if not rows:
                continue
            rows.sort(key=lambda r: r['colour_name'].lower())
            blocks.append({
                'template': template,
                'sizes': size_headers,
                'rows': rows,
            })
        blocks.sort(key=lambda b: (b['template'].display_name or '').lower())
        return blocks

    def _get_customer_matrix_blocks(self):
        """Per hoofdproduct+kleur a customer×size matrix of ordered quantities.

        Backs the always-printable "Productenmatrix per kleur en klant" report.
        Across ALL selected delivery pickings (``self``) it buckets every variant
        order line by its product template + colour -- colour being every attribute
        except the first one, which is the size (maat) by BAB convention, see the
        T-shirt template: line 1 = Maat, line 2 = Kleur. Within each bucket the
        rows are the customers that ordered and the columns are the sizes; each
        cell holds the summed *ordered* quantity.

        Each cell carries two numbers: the *ordered* quantity (from the sales
        order) and the *reserved* quantity (from the delivery moves). They have
        different scopes on purpose. Ordered is summed per unique sales order --
        a backorder carries the same order as its origin, so iterating pickings
        would double count; we deduplicate the orders (recordset union) and read
        each order's full ordered amount once, even when only part of it sits in
        the selected pickings. Reserved is summed straight from the moves on the
        selected pickings (``self.move_ids``), so it reflects what is actually
        reserved on exactly those transfers -- letting the slip show "besteld 6 /
        gereserveerd 4". Incoming, the third number, is not customer dependent and
        lives in the size column header instead of in the cells.

        Only PARTIALLY reserved tables are emitted: this report exists to show
        what still needs attention. A product+colour table is therefore left off
        when nothing is reserved yet anywhere in it (ordered-only quantities are
        not actionable on their own) and also when everything ordered is already
        reserved (besteld == gereserveerd in every cell -- nothing left to do).

        Returns one block per (template, colour), sorted by product then colour:
            {'template', 'colour_name',
             'sizes': [{'name', 'incoming'} per size column],
             'rows': [{'customer',
                       'cells': [{'ordered', 'reserved'} per size],
                       'total_ordered', 'total_reserved'}]}
        """
        Ptav = self.env['product.template.attribute.value']

        # bucket key (template id, sorted colour ptav ids) -> aggregation
        buckets = {}

        def get_row(template, size_ptav, colour_ptavs, customer, variant):
            """Fetch (creating if needed) the customer row for a template+colour."""
            bucket = buckets.setdefault(
                (template.id, tuple(colour_ptavs.ids)), {
                    'template': template,
                    'colour_ptavs': colour_ptavs,
                    'sizes': Ptav,
                    'variants': {},
                    'rows': {},
                })
            bucket['sizes'] |= size_ptav
            # One variant per size column (this template+colour+size); used to read
            # the size's incoming quantity for the column header.
            bucket['variants'].setdefault(size_ptav.id, variant)
            return bucket['rows'].setdefault(customer.id, {
                'customer': customer, 'ordered': {}, 'reserved': {}})

        # Ordered quantities. Gathered from the sales orders behind every selected
        # picking, deduplicated (recordset union) so an order split over a pick +
        # its outgoing transfer, or over a backorder, is only counted once. We
        # deliberately do NOT restrict to outgoing transfers: the matrix must also
        # be printable from the pick step (WH/PICK) of a multi-step delivery route.
        # Printed from a receipt only the received variants count (see
        # _get_matrix_report_pickings).
        product_filter = self.env.context.get('matrix_product_ids')
        orders = self.env['sale.order']
        # Printed for a receipt the open picks are the scope: b is what is still
        # to pick (their demand), read with the reservations below. What a done
        # pick already moved on to the next step is no longer at the stock
        # location and stays off.
        if not product_filter:
            for picking in self:
                orders |= picking._get_picking_orders()
        for order in orders:
            for line in order.order_line:
                if line.combo_item_id:
                    # Combo/kit child lines would double count against their parent.
                    continue
                if product_filter and line.product_id.id not in product_filter:
                    continue
                size_ptav, colour_ptavs = self._split_size_colour(
                    line.product_template_id, line.product_template_attribute_value_ids)
                if not size_ptav:
                    continue
                row = get_row(line.product_template_id, size_ptav, colour_ptavs,
                              order.partner_id, line.product_id)
                row['ordered'][size_ptav.id] = \
                    row['ordered'].get(size_ptav.id, 0) + line.product_uom_qty

        # Reserved quantities. Straight from the moves on the selected pickings, so
        # the figure reflects what is actually reserved on exactly those transfers
        # (move.quantity is the reserved quantity on an assigned move). Each move's
        # variant gives the same size/colour split as the ordered line above.
        for move in self.move_ids:
            if move.state == 'cancel' or not move.sale_line_id:
                continue
            if product_filter and move.product_id.id not in product_filter:
                continue
            variant = move.product_id
            size_ptav, colour_ptavs = self._split_size_colour(
                variant.product_tmpl_id, variant.product_template_attribute_value_ids)
            if not size_ptav:
                continue
            row = get_row(variant.product_tmpl_id, size_ptav, colour_ptavs,
                          move.sale_line_id.order_id.partner_id, variant)
            row['reserved'][size_ptav.id] = \
                row['reserved'].get(size_ptav.id, 0) + move.quantity
            if product_filter and move.state != 'done':
                row['ordered'][size_ptav.id] = \
                    row['ordered'].get(size_ptav.id, 0) + move.product_uom_qty

        # Warm the incoming-qty cache for every size variant in one batch so the
        # per-size header reads below don't each trigger a separate stock compute.
        self.env['product.product'].browse(list({
            v.id for b in buckets.values() for v in b['variants'].values()
        })).mapped('incoming_qty')

        blocks = []
        for bucket in buckets.values():
            template = bucket['template']
            # Columns: only sizes that occur (ordered or reserved), but kept in the
            # template's own size order (the size attribute's value sequence). Each
            # size header also carries its incoming quantity (forecasted stock
            # coming in for that template+colour+size variant) -- not customer
            # dependent, hence in the header rather than in the cells.
            size_line = template.valid_product_template_attribute_line_ids[0]
            ordered_sizes = size_line.product_template_value_ids._only_active()
            sizes = [s for s in ordered_sizes if s in bucket['sizes']]
            size_headers = [{
                'name': s.name,
                'incoming': bucket['variants'][s.id].incoming_qty,
            } for s in sizes]
            rows = []
            for row in bucket['rows'].values():
                cells = [{
                    'ordered': row['ordered'].get(s.id, 0),
                    'reserved': row['reserved'].get(s.id, 0),
                } for s in sizes]
                rows.append({
                    'customer': row['customer'],
                    'cells': cells,
                    'total_ordered': sum(c['ordered'] for c in cells),
                    'total_reserved': sum(c['reserved'] for c in cells),
                })
            # This report only lists what still needs attention, so a product+colour
            # table is shown only when it is PARTIALLY reserved. Two cases are left
            # off: nothing reserved yet anywhere (ordered-only quantities are not
            # actionable on their own) and everything already reserved (besteld ==
            # gereserveerd in every cell -> nothing left to do). "Fully reserved"
            # mirrors the report's own green/red cells (cell ordered == reserved).
            # Printed from a receipt the report shows how that receipt was spread
            # over the customers, so a fully reserved table stays on it too.
            any_reserved = any(row['total_reserved'] for row in rows)
            fully_reserved = all(
                cell['ordered'] == cell['reserved']
                for row in rows for cell in row['cells'])
            if not any_reserved or (fully_reserved and not product_filter):
                continue
            rows.sort(key=lambda r: (r['customer'].name or '').lower())
            blocks.append({
                'template': template,
                'colour_name': ' • '.join(bucket['colour_ptavs'].mapped('name')),
                'sizes': size_headers,
                'rows': rows,
            })
        blocks.sort(key=lambda b: (
            (b['template'].display_name or '').lower(), b['colour_name'].lower()))
        return blocks

    def _get_picking_orders(self):
        """All sales orders bundled in this picking.

        With stock_picking_group_by_partner_by_carrier (oca-osa) one delivery
        groups several orders per delivery address/carrier, exposed on the
        Many2many ``sale_ids`` (``sale_id`` then only holds one of them). Without
        that module ``sale_ids`` doesn't exist, so fall back on the singular
        ``sale_id`` and keep this report working stand-alone.
        """
        self.ensure_one()
        if 'sale_ids' in self._fields:
            return self.sale_ids
        return self.sale_id

    @staticmethod
    def _line_has_ptavs(line, sorted_ptav_ids):
        """True if this order line's attribute combination matches a matrix cell.

        Mirrors the ``has_ptavs`` helper inside sale.order._get_matrix: a cell is
        identified by its sorted (no_variant + template) attribute-value ids.
        """
        ptavs = line.product_no_variant_attribute_value_ids.ids \
            + line.product_template_attribute_value_ids.ids
        ptavs.sort()
        return ptavs == sorted_ptav_ids

    def _add_order_qty_to_matrix(self, matrix, order, template):
        """Overlay one order's ordered quantities onto a prebuilt matrix skeleton.

        This is the cheap half of sale.order._get_matrix: it only does the
        cell↔line attribute matching and ADDS onto each cell's running ``qty``.
        It deliberately does NOT rebuild the skeleton (headers + cells +
        per-cell ``_is_combination_possible``), which is the expensive part of
        _get_template_matrix and is identical for every order of the template.
        Used by _get_combined_matrixes to sum a delivery's bundled orders while
        building that skeleton only once.
        """
        order_lines = order.order_line.filtered(lambda line: line.product_template_id == template)
        if not order_lines:
            return
        for row in matrix['matrix']:
            for cell in row:
                # Label cells (first column) carry a 'name' and no 'ptav_ids'.
                if cell.get('name', False):
                    continue
                lines = order_lines.filtered(lambda line: self._line_has_ptavs(line, cell['ptav_ids']))
                if lines and not lines.combo_item_id:
                    cell['qty'] += sum(lines.mapped('product_uom_qty'))

    def _get_matrix_slip_moves(self, products=None):
        """The moves whose quantity the slip of this picking prints.

        After a receipt only the received variants (see _print_matrix_after_receipt):
        a variant reserved earlier from other stock is not part of this receipt.
        """
        self.ensure_one()
        moves = self.move_ids.filtered(lambda m: m.state != 'cancel')
        if products is None:
            product_ids = self.env.context.get('matrix_product_ids')
            products = product_ids and self.env['product.product'].browse(product_ids)
        if products:
            moves = moves.filtered(lambda m: m.product_id in products)
        return moves

    def _get_matrix_slip_quantities(self):
        """What the slip of this picking prints per matrix cell.

        Returns {'qty': {cell key: quantity}, 'replaced_keys': set of cell keys}.
        Cells are keyed like the matrix (sorted no_variant + template values of
        the sales order line, see _line_has_ptavs).

        Normally the reserved quantity. On the slips after a receipt (context
        matrix_slip_changes) only the change since the previous slips: what was
        added. When a hoofdproduct LOST part of its reservation on this pick (moved
        to another customer), its earlier slip is wrong, so that hoofdproduct gets
        a full new slip with the reservation now, marked as replacing the previous
        one; replaced_keys holds its cells.
        """
        self.ensure_one()
        moves = self._get_matrix_slip_moves()

        def key(move):
            line = move.sale_line_id
            return tuple(sorted(line.product_no_variant_attribute_value_ids.ids
                                + line.product_template_attribute_value_ids.ids))

        replaced_templates = self.env['product.template']
        if self.env.context.get('matrix_slip_changes'):
            replaced_templates = moves.filtered(lambda m: float_compare(
                m.quantity, m.matrix_printed_qty, precision_rounding=m.product_uom.rounding) < 0
            ).product_id.product_tmpl_id
        qty = {}
        replaced_keys = set()
        for move in moves:
            if move.product_id.product_tmpl_id in replaced_templates:
                replaced_keys.add(key(move))
                printed = move.quantity
            elif self.env.context.get('matrix_slip_changes'):
                printed = move.quantity - move.matrix_printed_qty
            else:
                printed = move.quantity
            qty[key(move)] = qty.get(key(move), 0) + printed
        return {'qty': qty, 'replaced_keys': replaced_keys}

    def _get_combined_matrixes(self, orders):
        """Variant matrices summed across ALL bundled orders of this picking.

        ``sale.order.get_report_matrixes`` builds one matrix per configurable
        hoofdproduct from a *single* order's lines. When a delivery groups
        several orders (see _get_picking_orders) the same hoofdproduct can occur
        in more than one order, and the user wants ONE matrix per hoofdproduct
        with the quantities added up — not a separate matrix per order.

        Every order's ``_get_matrix(template)`` returns the same skeleton for a
        given template (headers/cells come from product.template._get_template_
        matrix, which depends only on the template's attributes + company). The
        skeleton is the expensive bit (a ``_is_combination_possible`` check per
        cell), so we build it ONCE — via the first order's _get_matrix — and then
        only overlay each remaining order's quantities (_add_order_qty_to_matrix)
        instead of rebuilding it per order. Matters for bulk prints where
        stock_picking_group_by_partner_by_carrier bundles many orders per delivery.
        """
        self.ensure_one()
        # EVERY order contributes, whatever its "Print Variant Grids" setting says.
        # Stock get_report_matrixes honours that checkbox, and an earlier version
        # here did too, but this slip is a warehouse document rather than a
        # customer-facing one: the box has to be packed either way. A checkbox left
        # off on the sales order would silently drop the customer from the print
        # run, and nobody looks at that field for this purpose.
        all_lines = orders.order_line
        # Every configurable product -- i.e. a product WITH variants -- gets a
        # matrix, regardless of its Sales "Variant Selection" (product_add_mode).
        # We deliberately diverge here from stock sale.order.get_report_matrixes,
        # which only grids products set to Order Grid Entry
        # (product_add_mode == 'matrix'): for this delivery slip the matrix must
        # always be built as soon as the product has variants.
        grid_templates = all_lines.filtered('is_configurable_product').product_template_id
        # The slips printed after a receipt only carry the variants of that
        # receipt (see _print_matrix_after_receipt): the other variants on the
        # pick are printed with their own receipt. A grid cell is identified by
        # its attribute-value ids (see _line_has_ptavs).
        received_cells = None
        product_filter = self.env.context.get('matrix_product_ids')
        if product_filter:
            received = self.env['product.product'].browse(product_filter)
            grid_templates = grid_templates & received.product_tmpl_id
            # A cell also carries no-variant values, so match on "contains".
            received_cells = [
                set(p.product_template_attribute_value_ids.ids) for p in received]

        matrixes = []
        for template in grid_templates:
            # NO minimum number of order lines. Stock Odoo (and an earlier version
            # of this method) skips a template with a single line, on the grounds
            # that a one-cell grid is not a grid. That reasoning does not hold
            # here: the slip is not just a grid, it also carries the stock
            # location, the customer and the order. Drop it and the warehouse has
            # no paper saying something is waiting for that customer at all --
            # worse than a table with one box in it. Seen in the wild on S01829,
            # where 14 of the 33 hoofdproducten sit on a single line.
            combined = None
            for order in orders:
                if combined is None:
                    # First order builds the skeleton AND fills its own quantities.
                    combined = order._get_matrix(template)
                else:
                    # Remaining orders: only add their quantities onto the skeleton.
                    self._add_order_qty_to_matrix(combined, order, template)
            if combined is None:
                continue
            if received_cells is not None:
                # Empty the cells of variants that did not come in, so the
                # all-zero rows below drop the colours that were not received.
                for row in combined['matrix']:
                    for cell in row:
                        if 'qty' not in cell:
                            continue
                        cell_ptavs = set(cell.get('ptav_ids') or [])
                        if not any(ptavs <= cell_ptavs for ptavs in received_cells):
                            cell['qty'] = 0
            # Drop all-zero rows, exactly as get_report_matrixes does, but only
            # after summing so a row that is zero in one order but not another
            # survives.
            combined['matrix'] = [
                row for row in combined['matrix']
                if any(column.get('qty', 0) != 0 for column in row[1:])
            ]
            # Total ordered quantity of the hoofdproduct across this grid, shown
            # after the product name in the report header. Label cells (first
            # column) carry no 'qty' and are naturally excluded.
            combined['total_qty'] = sum(
                cell.get('qty', 0)
                for row in combined['matrix'] for cell in row if 'qty' in cell
            )
            matrixes.append(combined)
        return matrixes

    def _get_matrix_blocks(self):
        """Variant-matrix grids across these pickings, each paired with its picking.

        Used by the Productenmatrix report. Sorting by hoofdproduct (the product
        template shown top-left in each grid) means a BULK print over several
        deliveries groups the matrices by product instead of by customer/delivery;
        a single-delivery print just orders that delivery's matrices by product.

        Each grid is computed in its own picking's report language so a mixed-lang
        bulk print still shows each product/attribute name correctly. Per picking
        the matrices are summed across ALL its bundled orders (sale_ids), so a
        delivery grouping several orders shows added-up quantities per hoofdproduct.
        """
        # Only a BULK print (several deliveries at once) starts a fresh page per
        # hoofdproduct; a single-delivery print just packs its blocks back to back
        # (three to a page), so a few matrices don't waste a sheet each.
        bulk_print = len(self) > 1
        blocks = []
        for picking in self:
            orders = picking._get_picking_orders()
            if not orders:
                continue
            # matrix_hide_single_value_attrs drops constant attributes (e.g.
            # material) from the row labels, see product.template.attribute.value.
            orders = orders.with_context(
                lang=picking._get_report_lang(),
                matrix_hide_single_value_attrs=True,
            )
            for grid in picking._get_combined_matrixes(orders):
                blocks.append({'picking': picking, 'grid': grid})
        # grid['header'][0]['name'] is the product template's display_name (see
        # product.template._get_template_matrix); sort on it to group by hoofdproduct.
        blocks.sort(key=lambda block: (block['grid']['header'][0]['name'] or '').lower())
        # Flag the first block of each hoofdproduct group so a BULK print starts a
        # fresh page per product. For a single delivery new_product stays False
        # everywhere, so the report inserts no page breaks and the blocks just flow.
        previous_product = None
        for block in blocks:
            product_name = (block['grid']['header'][0]['name'] or '').lower()
            block['new_product'] = bulk_print and product_name != previous_product
            previous_product = product_name
        return blocks