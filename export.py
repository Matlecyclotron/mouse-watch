# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Export des données d'activité.

  - ODS (LibreOffice) : un classeur à six feuilles dont deux synthèses solaires,
    avec des cellules typées (dates, heures, nombres) et la ligne
    d'en-tête figée. Le fichier est écrit directement (archive ZIP + XML),
    sans bibliothèque supplémentaire.
  - CSV : fichiers texte UTF-8, virgule comme séparateur et point décimal,
    pour l'archive sur le NAS et les scripts.
"""
import csv
import datetime as dt
import io
import time
import zipfile
from xml.sax.saxutils import escape

import solar

SOURCE_NOTE = [
    "Données produites par rtsp-web (mouse-watch).",
    "Éphémérides (soleil, lune) : calculées localement à partir des coordonnées du site.",
    "Météo : Open-Meteo (https://open-meteo.com), données sous licence CC BY 4.0. "
    "Ce sont des données de modèles météorologiques, pas des mesures prises sur place.",
    "Un passage mesure une activité, pas un nombre d'animaux : le même animal peut passer "
    "plusieurs fois, et l'entrée ne se distingue pas de la sortie.",
    "Les passages supprimés restent comptés ; ceux marqués « fausse alerte » (par vous ou "
    "par le détecteur automatique) sont exclus.",
    "Le détecteur automatique (MegaDetector) dit s'il voit un animal, une personne ou un "
    "véhicule. Seul le marquage retenu est compté, jamais une simple proposition.",
    "Passages conserve le marquage de chaque segment retenu. Les synthèses comptent une présence "
    "au premier segment, avec priorité au marquage humain puis au premier segment identifié.",
    "Un taux reste vide si un des passages comptés débute hors des intervalles surveillés. "
    "Cette vérification s’applique séparément au total et à chaque groupe.",
    "Oiseaux inclut les oiseaux indéterminés. Rongeurs regroupe Souris, mulot, écureuil roux, "
    "campagnols du référentiel, rat surmulot et lérot. Autres inclut Autre animal et les autres "
    "espèces marquées. Les passages sans marquage sont non identifiés.",
    "Pour comparer plusieurs heures, diviser 100 fois la somme des passages par les heures "
    "surveillées cumulées, sans moyenner les taux. Exclure les fenêtres incertaines "
    "et les données manquantes pour la condition étudiée. Les relevés historiques sont approximatifs.",
    "Journées solaires et Nuits utilisent les bornes naturelles du soleil. Les fenêtres sont "
    "limitées aux dates demandées et à chaque site. Sans coordonnées ou sans les deux "
    "franchissements nécessaires, le cycle est omis. Les autres feuilles restent disponibles.",
    "Les deux premières et dernières heures se mesurent depuis les bornes naturelles. "
    "Elles se chevauchent si le jour dure moins de quatre heures.",
    "Nuits sépare les crépuscules et la nuit profonde (soleil sous −12°). Lune levée signifie "
    "au-dessus de 0°. Les comparaisons lunaires couvrent la nuit entière puis la nuit profonde seule.",
    "Météo de période : toute la fenêtre retenue. Météo de surveillance : uniquement les intervalles "
    "surveillés. Les valeurs sont supposées constantes et la pluie uniforme sur chaque heure UTC. "
    "Une variable manquante sur une partie de la durée laisse son agrégat vide.",
    "La hauteur au repère décrit le milieu de la fenêtre. La durée lune levée et les quatre "
    "durées solaires sont calculées aux franchissements, indépendamment du repère.",
]


SOLAR_FILES = {"Journées solaires": "journees_solaires", "Nuits": "nuits_solaires"}


def _filename(name):
    if name == "Nuits civiles":
        return "nuits.csv"  # compatibilité avec les scripts de la 6.7
    return SOLAR_FILES.get(name, name.lower()) + ".csv"


def tables(stats, gap=0, **filters) -> list:
    """Un même jeu de passages et une même borne pour toutes les feuilles."""
    now = time.time()
    filters["until"] = min(filters["until"], now) if filters.get("until") is not None else now
    segments, presences = stats.export_events(gap=gap, **filters)
    hourly = stats.hourly(events=presences, **filters)
    units = stats.units(events=presences, timelines=hourly.timelines, **filters)
    sheets = [("Passages", stats.passage_columns(), stats.iter_passages(events=segments, **filters)),
              ("Heures", hourly.columns, hourly.rows()),
              ("Nuits civiles" if stats.period == "night" else "Jours", stats.unit_columns(), units)]
    # Un seul parcours astronomique pour les deux feuilles complémentaires.
    cycles = {False: [], True: []}
    for night, period in solar.periods(hourly):
        cycles[night].append(period)
    for name in SOLAR_FILES:
        night = name == "Nuits"
        sheets.append((name, solar.columns(hourly.labels, night),
                       solar.rows(hourly, presences, night, cycles[night])))
    return sheets


# ----------------------------------------------------------------------- CSV
def _csv_value(value):
    if value is None:
        return ""
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return value


def _write_csv(out, columns, rows):
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([key for key, *_ in columns])
    for row in rows:
        writer.writerow([_csv_value(row.get(key)) for key, *_ in columns])


def csv_bytes(columns, rows) -> bytes:
    out = io.StringIO(newline="")
    _write_csv(out, columns, rows)
    return out.getvalue().encode("utf-8")


def single_csv(stats, table, gap=0, **filters):
    if table not in (*SOLAR_FILES.values(), "heures", "jours", "nuits"):
        return csv_bytes(stats.passage_columns(), stats.iter_passages(**filters))
    _, presences = stats.export_events(gap=gap, **filters)
    if table in ("jours", "nuits"):
        return csv_bytes(stats.unit_columns(), stats.units(events=presences, **filters))
    hourly = stats.hourly(events=presences, **filters)
    if table == "heures":
        return csv_bytes(hourly.columns, hourly.rows())
    night = table == SOLAR_FILES["Nuits"]
    return csv_bytes(solar.columns(hourly.labels, night), solar.rows(hourly, presences, night))


def _notes(gap):
    if not gap:
        return SOURCE_NOTE
    return [f"Regroupement des présences dans la sélection avec un délai de {gap} min. "
            "Même espèce, caméra et site, depuis la fin du passage précédent. "
            "Chaque groupe est compté au début de sa première présence. Les passages non marqués, Oiseau "
            "indéterminé et Autre animal restent distincts. Le détail Passages reste inchangé.",
            *SOURCE_NOTE]


def _descriptions(sheets):
    descriptions = {
        "Passages": "une ligne par segment",
        "Heures": "une ligne par caméra et par heure UTC, même sans passage",
        "Jours": "une ligne par jour civil et par caméra",
        "Nuits civiles": "une ligne de midi à midi par caméra",
        "Journées solaires": "du lever au coucher par caméra",
        "Nuits": "du coucher au lever suivant, date du coucher, par caméra",
    }
    for name, columns, _ in sheets:
        yield name, descriptions[name], columns


def notice_text(sheets, gap=0) -> str:
    lines = _notes(gap) + [""]
    for name, what, columns in _descriptions(sheets):
        title = f"{_filename(name)} — {what}"
        lines += [title, "-" * len(title)]
        lines += [f"{key} : {label}. {desc}" for key, label, _w, desc in columns]
        lines.append("")
    return "\n".join(lines)


def csv_files(stats, **filters) -> dict:
    sheets = tables(stats, **filters)
    files = {_filename(name): csv_bytes(cols, rows) for name, cols, rows in sheets}
    files["LISEZMOI.txt"] = notice_text(sheets, filters.get("gap", 0)).encode("utf-8")
    return files


def csv_zip(stats, **filters) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        sheets = tables(stats, **filters)
        for name, columns, rows in sheets:
            with zf.open(_filename(name), "w") as raw:
                with io.TextIOWrapper(raw, encoding="utf-8", newline="") as out:
                    _write_csv(out, columns, rows)
        zf.writestr("LISEZMOI.txt", notice_text(sheets, filters.get("gap", 0)))
    return buf.getvalue()


# ----------------------------------------------------------------------- ODS
_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
       'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
       'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
       'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
       'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
       'xmlns:number="urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0" '
       'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0" '
       'xmlns:ooo="http://openoffice.org/2004/office" '
       'office:version="1.3"')
_MIME = "application/vnd.oasis.opendocument.spreadsheet"


def _cell(value) -> str:
    if value is None or value == "":
        return "<table:table-cell/>"
    if isinstance(value, bool):
        value = "oui" if value else "non"
    if isinstance(value, dt.datetime):
        value = value.replace(microsecond=0)
        return (f'<table:table-cell table:style-name="ceDate" office:value-type="date" '
                f'office:date-value="{value.isoformat()}"><text:p>{value.isoformat(" ")}</text:p>'
                f'</table:table-cell>')
    if isinstance(value, dt.date):
        return (f'<table:table-cell table:style-name="ceDate" office:value-type="date" '
                f'office:date-value="{value.isoformat()}"><text:p>{value.strftime("%d/%m/%Y")}</text:p>'
                f'</table:table-cell>')
    if isinstance(value, dt.time):
        iso = f"PT{value.hour:02d}H{value.minute:02d}M{value.second:02d}S"
        return (f'<table:table-cell table:style-name="ceTime" office:value-type="time" '
                f'office:time-value="{iso}"><text:p>{value.strftime("%H:%M:%S")}</text:p>'
                f'</table:table-cell>')
    if isinstance(value, (int, float)):
        return (f'<table:table-cell office:value-type="float" office:value="{value!r}">'
                f'<text:p>{value}</text:p></table:table-cell>')
    return (f'<table:table-cell office:value-type="string"><text:p>{escape(str(value))}</text:p>'
            f'</table:table-cell>')


def _sheet(index, name, columns, rows):
    """Envoyer chaque ligne au compresseur sans assembler toute la feuille en mémoire."""
    yield f'<table:table table:name="{escape(name)}">'
    for i in range(len(columns)):
        yield f'<table:table-column table:style-name="co{index}_{i}"/>'
    yield "<table:table-row>" + "".join(
        f'<table:table-cell table:style-name="ceHead" office:value-type="string">'
        f'<text:p>{escape(label)}</text:p></table:table-cell>' for _k, label, *_ in columns
    ) + "</table:table-row>"
    for row in rows:
        yield "<table:table-row>" + "".join(_cell(row.get(key)) for key, *_ in columns) + "</table:table-row>"
    yield "</table:table>"


def _notice_rows(sheets, gap=0):
    rows = [{"a": line} for line in _notes(gap)] + [{}]
    for name, what, columns in _descriptions(sheets):
        rows.append({"a": f"Feuille « {name} » — {what}"})
        rows += [{"a": label, "b": desc} for _k, label, _w, desc in columns]
        rows.append({})
    return rows


def _freeze(name: str) -> str:
    # Garder la date, le site et la caméra visibles sur les synthèses très larges.
    fixed = 3 if name in SOLAR_FILES else 0
    item = lambda key, kind, value: (f'<config:config-item config:name="{key}" '
                                     f'config:type="{kind}">{value}</config:config-item>')
    return (f'<config:config-item-map-entry config:name="{escape(name)}">'
            + item("HorizontalSplitMode", "short", 2 if fixed else 0) + item("VerticalSplitMode", "short", 2)
            + item("HorizontalSplitPosition", "int", fixed) + item("VerticalSplitPosition", "int", 1)
            + item("ActiveSplitRange", "short", 3 if fixed else 2) + item("PositionLeft", "int", 0)
            + item("PositionRight", "int", fixed) + item("PositionTop", "int", 0)
            + item("PositionBottom", "int", 1) + "</config:config-item-map-entry>")


def ods_bytes(stats, **filters) -> bytes:
    sheets = tables(stats, **filters)
    notice_cols = [("a", "Colonne", 7.0, ""), ("b", "Signification", 22.0, "")]
    sheets.append(("Notice", notice_cols, _notice_rows(sheets, filters.get("gap", 0))))

    styles = []
    for si, (_name, columns, _rows) in enumerate(sheets):
        styles += [f'<style:style style:name="co{si}_{i}" style:family="table-column">'
                   f'<style:table-column-properties style:column-width="{width}cm"/></style:style>'
                   for i, (_k, _l, width, *_) in enumerate(columns)]
    content = (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {_NS}>'
        '<office:automatic-styles>' + "".join(styles) +
        '<number:date-style style:name="Ndate"><number:day number:style="long"/><number:text>/</number:text>'
        '<number:month number:style="long"/><number:text>/</number:text><number:year number:style="long"/>'
        '</number:date-style>'
        '<number:time-style style:name="Ntime"><number:hours number:style="long"/><number:text>:</number:text>'
        '<number:minutes number:style="long"/><number:text>:</number:text><number:seconds number:style="long"/>'
        '</number:time-style>'
        '<style:style style:name="ceDate" style:family="table-cell" style:data-style-name="Ndate"/>'
        '<style:style style:name="ceTime" style:family="table-cell" style:data-style-name="Ntime"/>'
        '<style:style style:name="ceHead" style:family="table-cell">'
        '<style:table-cell-properties fo:wrap-option="wrap"/>'
        '<style:text-properties fo:font-weight="bold"/></style:style>'
        '</office:automatic-styles><office:body><office:spreadsheet>'
    )
    settings = (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document-settings {_NS}><office:settings>'
        '<config:config-item-set config:name="ooo:view-settings">'
        '<config:config-item-map-indexed config:name="Views"><config:config-item-map-entry>'
        '<config:config-item config:name="ViewId" config:type="string">view1</config:config-item>'
        '<config:config-item-map-named config:name="Tables">'
        + "".join(_freeze(name) for name, _c, _r in sheets[:-1]) +
        '</config:config-item-map-named>'
        '<config:config-item config:name="ActiveTable" config:type="string">Passages</config:config-item>'
        '</config:config-item-map-entry></config:config-item-map-indexed>'
        '</config:config-item-set></office:settings></office:document-settings>')
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.3">'
        f'<manifest:file-entry manifest:full-path="/" manifest:version="1.3" manifest:media-type="{_MIME}"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        '<manifest:file-entry manifest:full-path="settings.xml" manifest:media-type="text/xml"/>'
        '</manifest:manifest>')

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # Le type MIME doit être le premier fichier de l'archive, non compressé
        zf.writestr(zipfile.ZipInfo("mimetype"), _MIME, compress_type=zipfile.ZIP_STORED)
        with zf.open("content.xml", "w") as output:
            output.write(content.encode())
            for index, (name, cols, rows) in enumerate(sheets):
                for part in _sheet(index, name, cols, rows):
                    output.write(part.encode())
            output.write(b"</office:spreadsheet></office:body></office:document-content>")
        for name, data in (("settings.xml", settings),
                           ("META-INF/manifest.xml", manifest)):
            zf.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()
