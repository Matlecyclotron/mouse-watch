# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Liste des espèces utilisées pour marquer les passages (version 6).

Un passage porte un marquage : vide (non marqué), « false » (fausse alerte)
ou la clé d'une espèce de cette liste. La liste est conservée dans la base
de l'application ; on peut y ajouter des espèces depuis l'interface et
supprimer celles qui ne sont pas utilisées.
"""
import re
import threading
import unicodedata

GROUPS = {"oiseau": "Oiseaux", "mammifere": "Mammifères", "autre": "Autres"}
SPECIAL = {"": "Non marqué", "false": "Fausse alerte"}
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")

# Liste de départ : espèces courantes des jardins français
DEFAULT_SPECIES = [
    ("oiseau", "Oiseau (espèce indéterminée)", "oiseau"),
    ("merle-noir", "Merle noir", "oiseau"),
    ("rougegorge", "Rougegorge familier", "oiseau"),
    ("moineau-domestique", "Moineau domestique", "oiseau"),
    ("pinson-des-arbres", "Pinson des arbres", "oiseau"),
    ("mesange-charbonniere", "Mésange charbonnière", "oiseau"),
    ("mesange-bleue", "Mésange bleue", "oiseau"),
    ("accenteur-mouchet", "Accenteur mouchet", "oiseau"),
    ("grive-musicienne", "Grive musicienne", "oiseau"),
    ("etourneau-sansonnet", "Étourneau sansonnet", "oiseau"),
    ("pigeon-ramier", "Pigeon ramier", "oiseau"),
    ("tourterelle-turque", "Tourterelle turque", "oiseau"),
    ("pie-bavarde", "Pie bavarde", "oiseau"),
    ("geai-des-chenes", "Geai des chênes", "oiseau"),
    ("souris", "Souris, mulot", "mammifere"),
    ("herisson", "Hérisson d'Europe", "mammifere"),
    ("ecureuil-roux", "Écureuil roux", "mammifere"),
    ("chat", "Chat", "mammifere"),
    ("renard-roux", "Renard roux", "mammifere"),
    ("autre", "Autre animal", "autre"),
]


class SpeciesError(ValueError):
    pass


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:48]


class SpeciesStore:
    """Espèces enregistrées dans la base des passages (events.db)."""

    def __init__(self, storage):
        self.storage = storage
        self._lock = threading.Lock()
        sql = storage._sql
        sql("""CREATE TABLE IF NOT EXISTS species (
                 key TEXT PRIMARY KEY, name TEXT NOT NULL, grp TEXT NOT NULL,
                 builtin INTEGER NOT NULL DEFAULT 0)""")
        if not sql("SELECT COUNT(*) FROM species", fetch=True)[0][0]:
            for key, name, grp in DEFAULT_SPECIES:
                sql("INSERT INTO species VALUES (?,?,?,1)", (key, name, grp))
        # Marquages des versions 3 à 5 : « mouse » et « other »
        sql("UPDATE events SET tag='souris' WHERE tag='mouse'")
        sql("UPDATE events SET tag='autre' WHERE tag='other'")
        for key in ("souris", "autre"):
            if not sql("SELECT 1 FROM species WHERE key=?", (key,), fetch=True):
                name, grp = {"souris": ("Souris, mulot", "mammifere"),
                             "autre": ("Autre animal", "autre")}[key]
                sql("INSERT INTO species VALUES (?,?,?,1)", (key, name, grp))

    def list(self) -> list:
        """Espèces avec leur nombre de passages marqués (hors passages supprimés)."""
        rows = self.storage._sql(
            "SELECT s.key, s.name, s.grp, s.builtin, "
            "(SELECT COUNT(*) FROM events e WHERE e.tag=s.key AND e.deleted=0) "
            "FROM species s", fetch=True)
        order = list(GROUPS)
        rows.sort(key=lambda r: (order.index(r[2]) if r[2] in order else 9,
                                 r[0] not in ("oiseau", "autre"), r[1].lower()))
        rank = {key: i for i, (key, _n, _g) in enumerate(DEFAULT_SPECIES)}
        # rank : ordre de la liste de départ (espèces les plus courantes d'abord),
        # utilisé pour proposer les raccourcis avant que des passages soient marqués
        return [{"key": k, "name": n, "group": g, "builtin": bool(b), "count": c,
                 "rank": rank.get(k, len(rank))}
                for k, n, g, b, c in rows]

    def names(self) -> dict:
        names = dict(SPECIAL)
        names.update({k: n for k, n, *_ in self.storage._sql(
            "SELECT key, name FROM species", fetch=True)})
        return names

    def exists(self, key: str) -> bool:
        return bool(self.storage._sql("SELECT 1 FROM species WHERE key=?", (key,), fetch=True))

    def valid_tag(self, tag) -> bool:
        return isinstance(tag, str) and (tag in SPECIAL or self.exists(tag))

    def add(self, name: str, group: str) -> dict:
        name = " ".join(str(name or "").split())[:60]
        if not name:
            raise SpeciesError("nom d'espèce vide")
        if group not in GROUPS:
            raise SpeciesError("groupe inconnu")
        base = slugify(name) or "espece"
        if base in SPECIAL or not KEY_RE.match(base):
            base = "espece-" + base
        with self._lock:
            for row in self.storage._sql("SELECT key, name FROM species", fetch=True):
                if row[1].lower() == name.lower():
                    raise SpeciesError(f"« {row[1]} » existe déjà")
            key, n = base, 2
            while self.exists(key):
                key, n = f"{base}-{n}", n + 1
            self.storage._sql("INSERT INTO species VALUES (?,?,?,0)", (key, name, group))
        return {"key": key, "name": name, "group": group, "builtin": False, "count": 0}

    def delete(self, key: str):
        used = self.storage._sql("SELECT COUNT(*) FROM events WHERE tag=?", (key,), fetch=True)[0][0]
        if used:
            raise SpeciesError(f"espèce utilisée par {used} passage(s)")
        self.storage._sql("DELETE FROM species WHERE key=?", (key,))
