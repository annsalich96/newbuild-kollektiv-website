"""Galerie automatisch: vergangene Events ohne Galerie bekommen 24 Fotos aus Drive.

Laeuft alle zwei Stunden ueber .github/workflows/galerie.yml. Fotos kommen als Originale aus
„NewBuild Kollektiv/Events/<Nummer> — <Kurztitel>/Photos“ (ueber die Drive-Ablage im Repo newbuild-intern).

Bedingungen: Event-Tag vorbei (hoechstens 120 Tage), Feld "gallery" leer, public/galerie/<slug>/ gibt es
noch nicht (sonst wurde die Galerie schon einmal gefuellt und bewusst geaendert), mindestens 20 Fotos,
letzter Upload mindestens 3 Stunden her.

Auswahl: Fotos in 24 gleich grosse Abschnitte des Abends teilen, je Abschnitt das schaerfste, gut
belichtete Bild, das keinem schon gewaehlten aehnelt. Bilder werden nur verkleinert, nie bearbeitet.

    GALERIE_URL=… GALERIE_KEY=… python3 scripts/galerie-auto.py [--test <slug>]
--wasserzeichen: legt fehlende Fassungen mit Wasserzeichen in Photos_watermarked ab. Name aus „Media Contacts“
(Einsätze/Kontakte), Datum und Sponsoren aus events.json.
--test zeigt nur die Auswahl fuer ein Event (egal ob schon gefuellt) und aendert nichts.
"""

import base64
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image, ImageOps

from watermark import watermark

ROOT = Path(__file__).resolve().parent.parent
# Vor der Automatik von Hand mit Wasserzeichen versehen (eigene Texte, z. B. OBLIK beim DAZ)
OHNE_WZ = {'session-01-ki-belohnt-ordnung', 'session-02-architecture-intelligence', 'session-03-ordner-zum-tool'}
ANZAHL, MINDESTENS, RUHE_STUNDEN, MAX_TAGE = 24, 20, 3, 120


def drive(action, **felder):
    body = json.dumps({'action': action, 'key': os.environ['GALERIE_KEY'], **felder}).encode()
    fehler = None
    for versuch in range(3):
        try:
            req = urllib.request.Request(os.environ['GALERIE_URL'], body, {'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=180) as r:
                out = json.loads(r.read())
        except Exception as e:  # Netz-/Google-Aussetzer: noch einmal
            fehler = type(e).__name__
            time.sleep(5 * (versuch + 1))
            continue
        if not out.get('ok'):
            sys.exit(f'Drive-Ablage: {out.get("error")}')
        return out
    sys.exit(f'Drive-Ablage nicht erreichbar ({fehler})')


def natuerlich(foto):
    return [foto['ordner']] + [(0, int(t), '') if t.isdigit() else (1, 0, t) for t in re.split(r'(\d+)', foto['name'].lower()) if t]


def merkmale(roh):
    im = Image.open(io.BytesIO(roh)).convert('RGB')
    im.thumbnail((400, 400))
    g = np.asarray(im.convert('L'), dtype=float)
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    klein = np.asarray(im.convert('L').resize((17, 16)), dtype=int)
    return {'schaerfe': float(np.percentile(np.abs(lap), 98)), 'hell': float(g.mean()),
            'hash': (klein[:, 1:] > klein[:, :-1]).ravel()}


def auswaehlen(fotos):
    """fotos: Liste mit Merkmalen in Reihenfolge des Abends -> gewaehlte Fotos"""
    rang = np.argsort(np.argsort([f['schaerfe'] for f in fotos])) / max(1, len(fotos) - 1)
    for f, r in zip(fotos, rang):
        f['wert'] = r - max(0, 45 - f['hell']) / 45 - max(0, f['hell'] - 200) / 55
    gewaehlt = []

    def neu(f):
        return all(np.count_nonzero(f['hash'] != g['hash']) > 60 for g in gewaehlt)

    for teil in np.array_split(np.arange(len(fotos)), min(ANZAHL, len(fotos))):
        for f in sorted((fotos[i] for i in teil), key=lambda f: -f['wert']):
            if neu(f):
                gewaehlt.append(f)
                break
    for f in sorted(fotos, key=lambda f: -f['wert']):  # Luecken auffuellen
        if len(gewaehlt) >= ANZAHL:
            break
        if f not in gewaehlt and neu(f):
            gewaehlt.append(f)
    ids = {f['id'] for f in gewaehlt}
    return [f for f in fotos if f['id'] in ids]


def fuellen(event, test):
    nummer, slug = event.get('number') or event['introLabel'], event['slug']
    fotos = sorted(drive('galerie_liste', nummer=nummer)['fotos'], key=natuerlich)
    if len(fotos) < MINDESTENS:
        print(f'{nummer}: {len(fotos)} Fotos in Drive, ab {MINDESTENS} geht es los')
        return
    if not test and time.time() - max(f['seit'] for f in fotos) / 1000 < RUHE_STUNDEN * 3600:
        print(f'{nummer}: Upload laeuft noch oder ist gerade fertig, naechster Lauf')
        return

    pakete = [fotos[i:i + 20] for i in range(0, len(fotos), 20)]
    with ThreadPoolExecutor(4) as pool:
        for paket, out in zip(pakete, pool.map(lambda p: drive('galerie_vorschau', nummer=nummer, ids=[f['id'] for f in p]), pakete)):
            bilder = {b['id']: b['base64'] for b in out['bilder']}
            for f in paket:
                if bilder.get(f['id']):
                    f.update(merkmale(base64.b64decode(bilder[f['id']])))
    lesbar = [f for f in fotos if 'hash' in f]
    print(f'{nummer}: {len(fotos)} Fotos, {len(lesbar)} mit Vorschau')
    if len(lesbar) < MINDESTENS:
        sys.exit(f'{nummer}: zu wenige Vorschaubilder von Drive')
    wahl = auswaehlen(lesbar)
    if test:
        print('\n'.join(f['name'] for f in wahl))
        return

    with tempfile.TemporaryDirectory() as tmp:
        def laden(f):
            pfad = Path(tmp) / f'{f["id"]}.jpg'
            roh = base64.b64decode(drive('galerie_foto', nummer=nummer, id=f['id'])['base64'])
            im = Image.open(io.BytesIO(roh))
            ex = im.getexif()
            zeit = ex.get_ifd(0x8769).get(36867) or ex.get(306) or ''
            im = ImageOps.exif_transpose(im).convert('RGB')
            im.save(pfad, 'JPEG', quality=95)
            return str(zeit), pfad
        with ThreadPoolExecutor(3) as pool:
            geladen = list(pool.map(laden, wahl))
        if all(z for z, _ in geladen):
            geladen.sort(key=lambda x: x[0])  # Aufnahmezeit = Ablauf des Abends
        subprocess.run([sys.executable, str(ROOT / 'scripts/galerie-bilder.py'), slug, *[str(p) for _, p in geladen]],
                       check=True, stdout=subprocess.DEVNULL)
    print(f'{nummer}: {len(geladen)} Fotos eingetragen')


def wasserzeichen(event):
    """Neue Fotos mit Wasserzeichen nach Photos_watermarked (Originale bleiben unveraendert)."""
    nummer = event.get('number') or event['introLabel']
    fotos = drive('galerie_liste', nummer=nummer)['fotos']
    if not fotos or time.time() - max(f['seit'] for f in fotos) / 1000 < RUHE_STUNDEN * 3600:
        print(f'{nummer}: Wasserzeichen warten auf (fertigen) Upload')
        return
    stand = drive('galerie_wz_stand', nummer=nummer, slug=event['slug'])
    fotos = [f for f in fotos if f['name'].lower().endswith(('.jpg', '.jpeg'))]
    offen = [f for f in fotos if f['name'] not in stand['vorhanden'][f['ordner']]]
    machbar = [f for f in offen if stand['credits'][f['ordner']]]
    if len(machbar) < len(offen):
        print(f'::warning::{nummer}: {len(offen) - len(machbar)} Fotos ohne Fotograf:in in „Media Contacts“ (Einsätze), kein Wasserzeichen')
    datum = re.search(r'[\d.]{8,}', event['date'])[0]
    sponsoren = [re.sub(r'^sponsored by ', '', s['name'], flags=re.I) for s in event.get('sponsors') or []]

    def eins(f):
        credit = re.sub(r'^photography\s+', '', stand['credits'][f['ordner']], flags=re.I)
        zeile = ' · '.join([credit, datum] + (['Sponsored by ' + ' & '.join(sponsoren)] if sponsoren else []))
        with tempfile.TemporaryDirectory() as tmp:
            ein, aus = Path(tmp) / 'ein.jpg', Path(tmp) / 'aus.jpg'
            ein.write_bytes(base64.b64decode(drive('galerie_foto', nummer=nummer, id=f['id'])['base64']))
            watermark(str(ein), str(aus), zeile)
            drive('galerie_wz_ablegen', nummer=nummer, id=f['id'], ordner=f['ordner'], base64=base64.b64encode(aus.read_bytes()).decode())

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(eins, machbar))
    print(f'{nummer}: {len(machbar)} neue Wasserzeichen, {len(fotos)} Fotos')


def main():
    nur_wz = sys.argv[1:] == ['--wasserzeichen']
    test = sys.argv[2] if len(sys.argv) == 3 and sys.argv[1] == '--test' else None
    heute = datetime.now(ZoneInfo('Europe/Berlin')).date()
    for event in json.loads((ROOT / 'src/content/events.json').read_text('utf-8'))['events']:
        if test:
            if event['slug'] == test:
                fuellen(event, True)
            continue
        m = re.search(r'(\d{1,2})\.(\d{1,2})\.(\d{4})', event.get('date', ''))
        if not m or not 1 <= (heute - date(int(m[3]), int(m[2]), int(m[1]))).days <= MAX_TAGE:
            continue
        if nur_wz:
            if event['slug'] not in OHNE_WZ:
                wasserzeichen(event)
        elif not event.get('gallery') and not (ROOT / 'public/galerie' / event['slug']).exists():
            fuellen(event, False)
    print('Fertig')


if __name__ == '__main__':
    main()
