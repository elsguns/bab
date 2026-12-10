"""Bouwt de importbestanden B, C, C2, E1, E2, G en H uit de leverancierslijst.

Draaien vanuit opladen_producten/. Zie 20260828_opladen_karntner_s27.html.

    input_klant/Textil Karntner S27.xlsx    de leverancierslijst, tabblad Blad1
    output_claude/20260824_karntner_exports.xls      de acht productie-exports

levert

    20260824_import_B_kenmerkwaarden.xlsx        de kleuren en kwaliteiten die nog niet bestaan
    20260824_import_C_hoofdproducten.xlsx        de nieuwe artikelen met hun drie kenmerklijnen
    20260824_import_C2_bestaande_artikelen.xlsx  het seizoenslabel op een artikel dat al bestaat
    20260824_import_E1_leveranciersprijzen.xlsx  de aankoopprijs
    20260824_import_E2_prijslijsten.xlsx         de verkoop- en de adviesprijs
    20260824_import_productinstellingen.xlsx     de vinkjes Verkoop/Inkoop en de routes
    20260824_import_175_gewicht.xlsx             het gewicht van het bestaande artikel

D (barcodes) en F (afbeeldingen) staan apart: die kunnen pas nadat C geladen is.

De importvolgorde is B -> C -> C2 -> E -> G -> H; elk bestand steunt op het
vorige. De gids beschrijft per stap waar te importeren.

Alles hieronder is afgeleid uit de bestanden van de S27-ronde en reproduceert
ze tot op de cel. Wat per collectie kan verschuiven staat bovenaan bij elkaar.
"""

import collections
import os
import xml.etree.ElementTree as ET

import openpyxl

BRON = 'input_klant/Textil Karntner S27.xlsx'
EXPORTS = 'output_claude/20260824_karntner_exports.xls'
UIT = 'output_claude'

LEVERANCIER = 'Textil Karntner GmbH & Co KG'
BEDRIJF = 'Vasa International'
SEIZOENSLABEL = 'Spring/Summer 27'
ADD_MODE = 'Ordermatrix ingave'

# De twee prijslijsten op hun databank-id: 58 krijgt de VKP, 21 de adviesprijs.
# Op naam matchen kan niet, prijslijstnamen zijn vertaalbaar -- zie de gids.
PRIJSLIJST_VKP = 58
PRIJSLIJST_ADVIES = 21

# Het merk bepaalt de productcategorie: All / Saleable / <merk>.
CATEGORIE_MASKER = 'All / Saleable / %s'

ROUTES = 'purchase_stock.route_warehouse0_buy,stock.route_warehouse0_mto'

# De leverancierslijst is Duitstalig. Deze drie woorden komen in de
# kwaliteitsomschrijvingen voor en hebben een Engelse tegenhanger die al in de
# databank staat; daardoor vallen 29 van de 64 waarden samen met een bestaande.
# De rest (Elasthan, Polyamid, Modal, recyceltes Polyester, ...) blijft Duits.
VERTALING_KWALITEIT = [
    ('Baumwolle', 'Cotton'),
    ('Viskose', 'Viscose'),
    ('Leinen', 'Linen'),
]

# Zes kleuren zijn dezelfde kleur als een waarde die al in de databank staat,
# met hetzelfde kleurnummer en een andere spelling. Ze worden niet aangemaakt --
# anders staan er twee waarden met dezelfde code naast elkaar, en dan is de
# interne referentie niet meer eenduidig. Deze tabel is met de hand samengesteld
# door de nieuwe kleuren naast de bestaande te leggen; bij een volgende collectie
# opnieuw nakijken.
SPELLING_KLEUR = {
    '67 dk. olive': '67 dk.olive',
    '58 dk. blue': '58 dk.blue',
    '58 dk.blau': '58 dk.blue',
    '48 anthrazit': '48 anthracite',
    '19 brown comb': '19 brown comb.',
    '26 brick comb,': '26 brick comb.',
}

# De landnamen staan er ook in het Duits en matchen dus niet op naam. Odoo's
# externe ID voor een land is base.<iso-code in kleine letters>.
LAND_NAAR_ISO = {
    'Bangladesch': 'bd',
    'China': 'cn',
    'Griechenland': 'gr',
    'Indien': 'in',
    'Italien': 'it',
    'Myanmar': 'mm',
    'Türkiye': 'tr',
}

# Kolom Omschrijving is niet schoon: spaties vooraan, wisselend hoofdlettergebruik
# en één artikel waar de leverancier "Niet gevonden" liet staan. Dit is de
# opkuis zoals ze in S27 doorgevoerd is.
#
# Let op de inconsistentie: 'T-Shirt' werd 'T-shirt', maar 'T-Shirt V-hals' bleef
# staan zoals het was. Dat is zo in productie geland. Bij een volgende collectie
# is dit de tabel om na te kijken -- niet blind overnemen.
OPKUIS_OMSCHRIJVING = {
    'T-Shirt': 'T-shirt',
    'T-Shirt 3/4 mouwen': 'T-shirt 3/4 mouwen',
    'Niet gevonden': 'T-shirt polo',
}

NS = '{urn:schemas-microsoft-com:office:spreadsheet}'


def blad(pad, naam):
    """Leest een tabblad uit een Excel-2003-XML-bestand (wat de serveractie maakt)."""
    for ws in ET.parse(pad).getroot().findall(NS + 'Worksheet'):
        if ws.get(NS + 'Name') == naam:
            rows = [[(c.find(NS + 'Data').text or '') if c.find(NS + 'Data') is not None else ''
                     for c in row.findall(NS + 'Cell')]
                    for row in ws.findall('.//' + NS + 'Row')]
            breedte = len(rows[0])
            return rows[0], [r + [''] * (breedte - len(r)) for r in rows[1:]]
    raise SystemExit('tabblad %r niet gevonden in %s' % (naam, pad))


def bewaar(wb, naam):
    wb.save(os.path.join(UIT, naam))
    telling = wb['import'].max_row - 1
    print('%-38s %5d rijen' % (naam, telling))


def breedtes(ws, kolommen):
    for letter, breedte in kolommen.items():
        ws.column_dimensions[letter].width = breedte


# ---------------------------------------------------------------- inlezen ----

wb = openpyxl.load_workbook(BRON, read_only=True)
# rij 1 is leeg, rij 2 is de kop, de gegevens beginnen op rij 3
regels = [r for r in wb['Blad1'].iter_rows(min_row=3, values_only=True) if r[0] is not None]

# de achttien kolommen van Blad1, op naam zodat de indexen leesbaar blijven.
# MODEL, OMS_ODOO, VARIANT, SEIZOEN en EAN worden hier niet gebruikt: de eerste
# twee zijn Duits of vuil, VARIANT is leeg in het hele bestand, SEIZOEN staat
# vast en de EAN's gaan pas bij stap D naar Odoo.
ART, MODEL, OMS, OMS_ODOO, VARIANT, KLEURNR, KLEUR, KWALITEIT = range(8)
AKP, VKP, ADVIES, MAAT, SEIZOEN, EAN, MERK, LAND, HS, GEWICHT = range(8, 18)

artikelen = collections.OrderedDict()
for r in regels:
    nummer = str(r[ART]).strip()
    a = artikelen.setdefault(nummer, {
        'kleuren': [], 'maten': [], 'kwaliteiten': [], 'kleurnr': {},
        'omschrijving': r[OMS], 'merk': r[MERK], 'land': r[LAND],
        'hs': r[HS], 'gewicht': r[GEWICHT],
        'akp': r[AKP], 'vkp': r[VKP], 'advies': r[ADVIES],
    })
    # de volgorde van voorkomen aanhouden, niet sorteren: zo staan de kleuren
    # in Odoo in dezelfde volgorde als in de lijst van de leverancier
    kleur = SPELLING_KLEUR.get(r[KLEUR], r[KLEUR])
    for sleutel, waarde in (('kleuren', kleur), ('maten', r[MAAT])):
        if waarde not in a[sleutel]:
            a[sleutel].append(waarde)
    a['kleurnr'][kleur] = str(r[KLEURNR]).strip()
    kwaliteit = r[KWALITEIT]
    for duits, engels in VERTALING_KWALITEIT:
        kwaliteit = kwaliteit.replace(duits, engels)
    if kwaliteit not in a['kwaliteiten']:
        a['kwaliteiten'].append(kwaliteit)

# wat er al in productie staat
_, uitvoer_waarden = blad(EXPORTS, '1 attribuutwaarden')
bestaande_waarde = {(r[1], r[2]): r[0] for r in uitvoer_waarden}

kop_tmpl, uitvoer_templates = blad(EXPORTS, '2 hoofdproducten')
i_prefix, i_tags = kop_tmpl.index('code_prefix'), kop_tmpl.index('product_tag_ids')
i_gewicht = kop_tmpl.index('weight')
bestaand_product = {r[i_prefix]: r for r in uitvoer_templates}

_, uitvoer_merken = blad(EXPORTS, '4 merken')
merk_id = {r[1]: r[0] for r in uitvoer_merken}
_, uitvoer_categorieen = blad(EXPORTS, '5 categorieen')
categorie_id = {r[1]: r[0] for r in uitvoer_categorieen}
_, uitvoer_prijslijsten = blad(EXPORTS, '7 prijslijsten')
prijslijst_id = {int(r[0].split('_')[-2]): r[0] for r in uitvoer_prijslijsten}

nieuw = [a for a in artikelen if a not in bestaand_product]
bestaand = [a for a in artikelen if a in bestaand_product]
print('%d artikelen: %d nieuw, %d bestaat al (%s)'
      % (len(artikelen), len(nieuw), len(bestaand), ', '.join(bestaand)))

# ------------------------------------------------------- B: kenmerkwaarden ----
# Alles wat nog niet bestaat moet eerst aangemaakt worden, met een externe ID
# waar C naar kan verwijzen. Maten zitten er niet bij: die bestaan alle vijftien.
#
# De code moet altijd mee. Blijft ze leeg, dan verzint product_variant_default_code
# er een uit de eerste twee tekens van de naam -- en bij kleur komt die code in
# de interne referentie terecht, dus twee kleuren die zo beginnen botsen. Ook bij
# Kwaliteit/materiaal moet ze ingevuld zijn: één waarde zonder code laat de
# referentie van élke variant van dat product leeg.

# alleen wat de nieuwe artikelen nodig hebben: een bestaand artikel houdt de
# kenmerklijnen die het al heeft, dus een afwijkende schrijfwijze in de bron
# hoeft daar niet aangemaakt te worden
nieuwe_kleuren = {}
for nummer in nieuw:
    a = artikelen[nummer]
    for kleur in a['kleuren']:
        if ('Kleur Kartner', kleur) not in bestaande_waarde:
            nieuwe_kleuren[kleur] = a['kleurnr'][kleur]

nieuwe_kwaliteiten = {kw for nummer in nieuw for kw in artikelen[nummer]['kwaliteiten']
                      if ('Kwaliteit/materiaal', kw) not in bestaande_waarde}

waarde_id = {}
rijen_b = []
# kleuren op kleurnummer, kwaliteiten alfabetisch -- zo staan ze geordend in de lijst
for n, kleur in enumerate(sorted(nieuwe_kleuren, key=lambda k: (int(nieuwe_kleuren[k]), k)), 1):
    sleutel = '__import__.karntner_s27_kleur_%03d' % n
    waarde_id[('Kleur Kartner', kleur)] = sleutel
    rijen_b.append((sleutel, 'Kleur Kartner', kleur, kleur.split()[0]))
for n, kwaliteit in enumerate(sorted(nieuwe_kwaliteiten), 1):
    sleutel = '__import__.karntner_s27_kwaliteit_%03d' % n
    waarde_id[('Kwaliteit/materiaal', kwaliteit)] = sleutel
    # dezelfde code die de module zelf zou verzinnen, maar dan expliciet
    rijen_b.append((sleutel, 'Kwaliteit/materiaal', kwaliteit, kwaliteit[:2]))

nw = openpyxl.Workbook()
ws = nw.active
ws.title = 'import'
ws.append(['id', 'attribute_id', 'name', 'code'])
for rij in rijen_b:
    ws.append(list(rij))
breedtes(ws, {'A': 40, 'B': 20, 'C': 44, 'D': 8})
bewaar(nw, '20260824_import_B_kenmerkwaarden.xlsx')


def waarde_ids(kenmerk, waarden):
    """De externe ID's van een kenmerklijn: bestaande waarden houden de hunne,
    nieuwe krijgen de __import__-ID die B aanmaakt."""
    uit = []
    for w in waarden:
        sleutel = bestaande_waarde.get((kenmerk, w)) or waarde_id.get((kenmerk, w))
        if not sleutel:
            raise SystemExit('geen ID voor %s %r' % (kenmerk, w))
        uit.append(sleutel)
    return ','.join(uit)


def naam_van(nummer):
    omschrijving = artikelen[nummer]['omschrijving'].strip()
    return '%s %s' % (nummer, OPKUIS_OMSCHRIJVING.get(omschrijving, omschrijving))


# ------------------------------------------------------- C: hoofdproducten ----
# Elk artikel beslaat drie rijen: de hoofdrij met de kleurenlijn, dan een rij
# voor de maten en een voor de kwaliteit. Op die vervolgrijen blijven alle andere
# kolommen leeg -- ze horen bij hetzelfde record.
#
# Dit bestand is NIET herhaalbaar: een tweede inlezing voegt bij elk product drie
# kenmerklijnen toe in plaats van ze te vervangen. Loopt de import halverwege
# mis, herstel dan eerst.

nw = openpyxl.Workbook()
ws = nw.active
ws.title = 'import'
ws.append(['id', 'company_id', 'name', 'code_prefix', 'reference_mask',
           'product_brand_id/id', 'categ_id/id', 'country_of_origin/id', 'hs_code',
           'weight', 'product_tag_ids', 'product_add_mode',
           'attribute_line_ids/attribute_id', 'attribute_line_ids/value_ids/id'])

for nummer in nieuw:
    a = artikelen[nummer]
    ws.append([
        '__export__.product_template_%s' % nummer,
        BEDRIJF,
        naam_van(nummer),
        nummer,
        # de mask bouwt de interne referentie op: 71102-10-S
        '%s-[Kleur Kartner]-[Kledingmaat]' % nummer,
        merk_id[a['merk']],
        categorie_id[CATEGORIE_MASKER % a['merk']],
        'base.%s' % LAND_NAAR_ISO[a['land']],
        a['hs'],
        a['gewicht'],
        SEIZOENSLABEL,
        ADD_MODE,
        'Kleur Kartner',
        waarde_ids('Kleur Kartner', a['kleuren']),
    ])
    for kenmerk, waarden in (('Kledingmaat', a['maten']),
                             ('Kwaliteit/materiaal', a['kwaliteiten'])):
        ws.append([None] * 12 + [kenmerk, waarde_ids(kenmerk, waarden)])

breedtes(ws, {'A': 36, 'B': 18, 'C': 28, 'D': 12, 'E': 34, 'F': 38, 'G': 40,
              'H': 20, 'I': 12, 'J': 8, 'K': 18, 'L': 20, 'M': 20, 'N': 60})

wsc = nw.create_sheet('controle')
wsc.append(['artikel', 'naam', 'merk', 'land', 'kleuren', 'maten', 'kwaliteiten', 'varianten'])
for nummer, a in artikelen.items():
    k, m, q = len(a['kleuren']), len(a['maten']), len(a['kwaliteiten'])
    wsc.append([nummer, naam_van(nummer), a['merk'], a['land'], k, m, q, k * m * q])
breedtes(wsc, {'A': 10, 'B': 28, 'C': 14, 'D': 14, 'E': 9, 'F': 8, 'G': 12, 'H': 10})
bewaar(nw, '20260824_import_C_hoofdproducten.xlsx')

# ------------------------------------------------ C2: artikelen die bestaan ----
# Een bestaand artikel kan niet mee in C. De kolom attribute_line_ids geldt voor
# elke rij en is niet over te slaan: ingevuld verdubbelt ze de kenmerklijnen tot
# over de variantenlimiet, leeg wist ze de bestaande. Dus een apart bestand met
# enkel de kolom die wél moet wijzigen.

nw = openpyxl.Workbook()
ws = nw.active
ws.title = 'import'
ws.append(['id', 'product_tag_ids'])
for nummer in bestaand:
    oude_tags = bestaand_product[nummer][i_tags]
    # het oude label blijft staan; product_tag_ids vervangt de hele lijst
    tags = [t for t in oude_tags.split(',') if t] + [SEIZOENSLABEL]
    ws.append(['__export__.product_template_%s' % nummer, ','.join(tags)])
breedtes(ws, {'A': 36, 'B': 34})
bewaar(nw, '20260824_import_C2_bestaande_artikelen.xlsx')

# ---------------------------------------------------------- E1: aankoopprijs ----

nw = openpyxl.Workbook()
ws = nw.active
ws.title = 'import'
ws.append(['product_tmpl_id/id', 'partner_id', 'company_id', 'price'])
for nummer in nieuw:
    ws.append(['__export__.product_template_%s' % nummer, LEVERANCIER, BEDRIJF,
               artikelen[nummer]['akp']])
breedtes(ws, {'A': 36, 'B': 34, 'C': 18, 'D': 10})
bewaar(nw, '20260824_import_E1_leveranciersprijzen.xlsx')

# ------------------------------------------------- E2: verkoop- en adviesprijs ----

nw = openpyxl.Workbook()
ws = nw.active
ws.title = 'import'
ws.append(['pricelist_id/id', 'product_tmpl_id/id', 'applied_on', 'compute_price',
           'fixed_price'])
for nummer in nieuw:
    a = artikelen[nummer]
    for lijst, prijs in ((PRIJSLIJST_VKP, a['vkp']), (PRIJSLIJST_ADVIES, a['advies'])):
        ws.append([prijslijst_id[lijst], '__export__.product_template_%s' % nummer,
                   'Product', 'Vaste prijs', prijs])
breedtes(ws, {'A': 40, 'B': 36, 'C': 12, 'D': 14, 'E': 12})
bewaar(nw, '20260824_import_E2_prijslijsten.xlsx')

# ------------------------------------------------------ G: vinkjes en routes ----
# Er staat een gebruikersstandaard op sale_ok en purchase_ok met waarde false,
# dus elk nieuw product komt binnen met beide vinkjes uit -- ook via een import.
# Een veld dat niet in het bestand staat, krijgt de standaardwaarde. Deze stap
# valt het makkelijkst weg en je merkt er niets van tot iemand zo'n artikel op
# een verkooporder probeert te zetten.

nw = openpyxl.Workbook()
ws = nw.active
ws.title = 'import'
ws.append(['id', 'sale_ok', 'purchase_ok', 'route_ids/id'])
for nummer in nieuw:
    # route_ids is een many2many: beide routes moeten in de cel, want de import
    # vervangt de hele lijst
    ws.append(['__export__.product_template_%s' % nummer, 'True', 'True', ROUTES])
breedtes(ws, {'A': 36, 'B': 10, 'C': 12, 'D': 66})
bewaar(nw, '20260824_import_productinstellingen.xlsx')

# -------------------------------------------------- H: gewicht dat op 0 staat ----
# Bij de vorige collectie stond het gewicht in de bron als tekst met een komma
# ("0,1500") en las Odoo dat als nul. Dit zet het recht voor de artikelen die al
# bestonden; nieuwe artikelen krijgen hun gewicht al via C.

nw = openpyxl.Workbook()
ws = nw.active
ws.title = 'import'
ws.append(['id', 'weight'])
for nummer in bestaand:
    ws.append(['__export__.product_template_%s' % nummer, artikelen[nummer]['gewicht']])
    if float(bestaand_product[nummer][i_gewicht] or 0) == float(artikelen[nummer]['gewicht']):
        print('   (artikel %s heeft dit gewicht al -- de rij is dan overbodig)' % nummer)
breedtes(ws, {'A': 36, 'B': 10})
bewaar(nw, '20260824_import_175_gewicht.xlsx')
