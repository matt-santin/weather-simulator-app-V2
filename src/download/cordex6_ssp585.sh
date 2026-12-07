#!/bin/zsh
# SSP5-8.5 de MPI-ESM1-2-HR / ICON-CLM, 2015-2100, 15 variables journalières
# (environ 216 Go), pour le calendrier d'années recalé.
#
#     caffeinate -i zsh src/download/cordex6_ssp585.sh
#
# Depuis la racine du dépôt, LaCie branché, Mac sur secteur. Variable par
# variable : téléchargement sur le Mac (SHA256 d'ESGF), puis copie sur le
# LaCie, vérification MD5, inscription dans data/archive.txt et suppression
# sur le Mac (src.archive --free), puis instantanés locaux de Time Machine
# allégés pour rendre la place. Relancer le même appel reprend où il s'est
# arrêté : les fichiers archivés sont sautés, un fichier interrompu reprend
# depuis son .part.

set -u
cd "${0:A:h}/../.."
PY=${PY:-/Users/matthieu/Projets_data/VirtualEnv/weather_simulator_v2/bin/python}
DIR=cordex/eur12_mpi-esm1-2-hr_icon-clm
LOG=data/$DIR
LACIE=/Volumes/LaCie
VARS=(tas tasmax tasmin hurs huss pr clt sfcWind rsds rlds rsus ps evspsbl zg500 psl)

archiver() {
    if [[ ! -d $LACIE ]]; then
        echo "$(date '+%F %T') LaCie absent : arret" | tee -a $LOG/collecte.log
        exit 1
    fi
    $PY -m src.archive --free $DIR >> $LOG/archivage.log 2>&1
    tmutil thinlocalsnapshots / 300000000000 4 > /dev/null
}

for v in $VARS; do
    [[ -d $LACIE ]] || { echo "$(date '+%F %T') LaCie absent : arret" | tee -a $LOG/collecte.log; exit 1; }
    echo "$(date '+%F %T') $v ssp585" >> $LOG/collecte.log
    $PY -m src.download.cordex6 $v --years 2015-2100 --scenario ssp585 >> $LOG/collecte.log 2>&1
    archiver
    echo "$(date '+%F %T') $v fini, $(df -h / | awk 'NR==2 {print $4}') libres sur le Mac" | tee -a $LOG/collecte.log
done

# Le dernier fichier, trop récent pour l'archivage (5 minutes), part ici.
sleep 300
archiver
echo "$(date '+%F %T') ssp585 termine ; relancer pour reprendre d'eventuels echecs" | tee -a $LOG/collecte.log
