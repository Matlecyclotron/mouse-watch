# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Export des données d'activité.

  - ODS (LibreOffice) : un classeur à quatre feuilles, Passages, Heures, Jours (ou
    Nuits, selon la période étudiée) et Notice, avec des cellules typées (dates, heures, nombres) et la ligne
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
    "La hauteur au repère décrit le milieu de la fenêtre. La durée lune levée et les quatre "
    "durées solaires sont calculées aux franchissements, indépendamment du repère.",
]


def _unit_sheet(stats):
    """(nom de feuille, nom de fichier CSV, intitulé) selon la période étudiée."""
    if stats.period == "night":
        return "Nuits", "nuits.csv", "une ligne par nuit et par caméra"
    return "Jours", "jours.csv", "une ligne par jour et par caméra"


def tables(stats, **filters) -> list:
    """Un même jeu de passages et une même borne pour toutes les feuilles."""
    now = time.time()
    filters["until"] = min(filters["until"], now) if filters.get("until") is not None else now
    segments, presences = stats.export_events(**filters)
    hourly = stats.hourly(events=presences, **filters)
    return [("Passages", stats.passage_columns(), stats.passages(events=segments, **filters)),
            ("Heures", hourly.columns, hourly.rows()),
            (_unit_sheet(stats)[0], stats.unit_columns(), stats.units(events=presences, timelines=hourly.timelines, **filters))]


# ----------------------------------------------------------------------- CSV
def _csv_value(value):
    if value is None:
        return ""
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return value


def csv_bytes(columns, rows) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([key for key, *_ in columns])
    for row in rows:
        writer.writerow([_csv_value(row.get(key)) for key, *_ in columns])
    return out.getvalue().encode("utf-8")


def single_csv(stats, table, **filters):
    if table == "heures":
        hourly = stats.hourly(**filters)
        return csv_bytes(hourly.columns, hourly.rows())
    if table in ("jours", "nuits"):
        return csv_bytes(stats.unit_columns(), stats.units(**filters))
    return csv_bytes(stats.passage_columns(), stats.passages(**filters))


def _descriptions(stats, hourly_columns):
    sheet, _, what = _unit_sheet(stats)
    return [("Passages", "une ligne par segment", stats.passage_columns()),
            ("Heures", "une ligne par caméra et par heure UTC, même sans passage", hourly_columns),
            (sheet, what, stats.unit_columns())]


def notice_text(stats, hourly_columns) -> str:
    lines = list(SOURCE_NOTE) + [""]
    for name, what, columns in _descriptions(stats, hourly_columns):
        title = f"{name.lower()}.csv — {what}"
        lines += [title, "-" * len(title)]
        lines += [f"{key} : {label}. {desc}" for key, label, _w, desc in columns]
        lines.append("")
    return "\n".join(lines)


def csv_files(stats, **filters) -> dict:
    sheets = tables(stats, **filters)
    files = {name.lower() + ".csv": csv_bytes(cols, rows) for name, cols, rows in sheets}
    files["LISEZMOI.txt"] = notice_text(stats, sheets[1][1]).encode("utf-8")
    return files


def csv_zip(stats, **filters) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in csv_files(stats, **filters).items():
            zf.writestr(name, data)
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


def _notice_rows(stats, hourly_columns):
    rows = [{"a": line} for line in SOURCE_NOTE] + [{}]
    for name, what, columns in _descriptions(stats, hourly_columns):
        rows.append({"a": f"Feuille « {name} » — {what}"})
        rows += [{"a": label, "b": desc} for _k, label, _w, desc in columns]
        rows.append({})
    return rows


def _freeze(name: str) -> str:
    item = lambda key, kind, value: (f'<config:config-item config:name="{key}" '
                                     f'config:type="{kind}">{value}</config:config-item>')
    return (f'<config:config-item-map-entry config:name="{escape(name)}">'
            + item("HorizontalSplitMode", "short", 0) + item("VerticalSplitMode", "short", 2)
            + item("HorizontalSplitPosition", "int", 0) + item("VerticalSplitPosition", "int", 1)
            + item("ActiveSplitRange", "short", 2) + item("PositionLeft", "int", 0)
            + item("PositionRight", "int", 0) + item("PositionTop", "int", 0)
            + item("PositionBottom", "int", 1) + "</config:config-item-map-entry>")


def ods_bytes(stats, **filters) -> bytes:
    sheets = tables(stats, **filters)
    notice_cols = [("a", "Colonne", 7.0, ""), ("b", "Signification", 22.0, "")]
    sheets.append(("Notice", notice_cols, _notice_rows(stats, sheets[1][1])))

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
