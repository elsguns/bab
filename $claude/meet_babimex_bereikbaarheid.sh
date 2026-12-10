#!/bin/bash
# Meet de bereikbaarheid van babimex.be van buitenaf.
#
# Waarom: het Babimex-account op odoo.sh heeft geen rechten op de logs, shell of SSH,
# dus bij "too many requests" of Bad Gateway is er geen zicht van binnenuit. Deze lus
# levert wel een tijdstip en een bewaarde foutpagina om aan de partner te bezorgen.
#
# Gebruik:  ./meet_babimex_bereikbaarheid.sh [uitvoermap] [aantal_rondes] [seconden_tussen]
# Standaard: huidige map, 180 rondes, 10 s  (= een half uur)

D=${1:-$PWD}
RONDES=${2:-180}
PAUZE=${3:-10}
OUT="$D/bereikbaarheid_$(date +%Y%m%d_%H%M).log"
: > "$OUT"

for i in $(seq 1 "$RONDES"); do
  ts=$(date +%H:%M:%S)
  for path in / /shop /web/login; do
    r=$(curl -s -o /dev/null -w "%{http_code} %{time_total}" --max-time 40 "https://www.babimex.be$path")
    code=${r%% *}
    echo "$ts $path $r" >> "$OUT"
    # Alles buiten een normaal antwoord vastleggen: headers en body, met tijdstip in de naam.
    if [ "$code" != "200" ] && [ "$code" != "303" ] && [ "$code" != "302" ]; then
      f="$D/fout_${code}_$(date +%H%M%S).txt"
      curl -s -D - --max-time 40 "https://www.babimex.be$path" > "$f" 2>&1
      echo "  -> bewaard in $f" >> "$OUT"
    fi
  done
  sleep "$PAUZE"
done
echo "KLAAR" >> "$OUT"

# Samenvatting
awk '$1!="KLAAR"{print $3}' "$OUT" | sort | uniq -c
