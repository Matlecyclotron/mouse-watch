# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Liste des espèces utilisées pour marquer les passages (version 6).

Un passage porte un marquage : vide (non marqué), « false » (fausse alerte)
ou la clé d'une espèce de cette liste. La liste est conservée dans la base
de l'application ; on peut y ajouter des espèces depuis l'interface et
supprimer celles qui ne sont pas utilisées.

Version 6.2 : chaque espèce peut porter un nom latin et un nom anglais.
Le nom latin s'affiche à côté du nom français ; le nom anglais ne s'affiche
pas : il sert seulement à l'identification automatique (BioCLIP 2), qui
reconnaît mieux « Turdus merula (Common blackbird) » que le nom latin seul.
Une espèce peut regrouper plusieurs noms latins, séparés par « ; » (par
exemple « Souris, mulot ») : les confiances de chacun s'additionnent.

En plus des espèces de la liste, l'identification compare l'animal à des
espèces de référence (REFERENCE_SPECIES), courantes en France mais absentes
de la liste : un pic épeiche n'est ainsi pas forcé vers l'espèce la plus
proche de la liste. Une espèce de référence n'est jamais marquée
automatiquement ; proposée dans la visionneuse, elle s'ajoute à la liste
d'un clic.
"""
import re
import threading
import unicodedata

GROUPS = {"oiseau": "Oiseaux", "mammifere": "Mammifères", "autre": "Autres"}
SPECIAL = {"": "Non marqué", "false": "Fausse alerte"}
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")

# Liste de départ : espèces courantes des jardins français
# (clé, nom français, groupe, nom latin, nom anglais)
DEFAULT_SPECIES = [
    ("oiseau", "Oiseau (espèce indéterminée)", "oiseau", "", ""),
    ("merle-noir", "Merle noir", "oiseau", "Turdus merula", "Common blackbird"),
    ("rougegorge", "Rougegorge familier", "oiseau", "Erithacus rubecula", "European robin"),
    ("moineau-domestique", "Moineau domestique", "oiseau", "Passer domesticus", "House sparrow"),
    ("pinson-des-arbres", "Pinson des arbres", "oiseau", "Fringilla coelebs", "Common chaffinch"),
    ("mesange-charbonniere", "Mésange charbonnière", "oiseau", "Parus major", "Great tit"),
    ("mesange-bleue", "Mésange bleue", "oiseau", "Cyanistes caeruleus", "Eurasian blue tit"),
    ("accenteur-mouchet", "Accenteur mouchet", "oiseau", "Prunella modularis", "Dunnock"),
    ("grive-musicienne", "Grive musicienne", "oiseau", "Turdus philomelos", "Song thrush"),
    ("etourneau-sansonnet", "Étourneau sansonnet", "oiseau", "Sturnus vulgaris", "Common starling"),
    ("pigeon-ramier", "Pigeon ramier", "oiseau", "Columba palumbus", "Common wood pigeon"),
    ("tourterelle-turque", "Tourterelle turque", "oiseau", "Streptopelia decaocto",
     "Eurasian collared dove"),
    ("pie-bavarde", "Pie bavarde", "oiseau", "Pica pica", "Eurasian magpie"),
    ("geai-des-chenes", "Geai des chênes", "oiseau", "Garrulus glandarius", "Eurasian jay"),
    ("souris", "Souris, mulot", "mammifere", "Apodemus sylvaticus; Mus musculus",
     "Wood mouse; House mouse"),
    ("herisson", "Hérisson d'Europe", "mammifere", "Erinaceus europaeus", "European hedgehog"),
    ("ecureuil-roux", "Écureuil roux", "mammifere", "Sciurus vulgaris", "Red squirrel"),
    ("chat", "Chat", "mammifere", "Felis catus", "Domestic cat"),
    ("renard-roux", "Renard roux", "mammifere", "Vulpes vulpes", "Red fox"),
    ("autre", "Autre animal", "autre", "", ""),
]

# Espèces de référence : proposées par l'identification sans être dans la
# liste ; ajoutées à la liste quand on les choisit (mêmes champs).
REFERENCE_SPECIES = [
    ("pic-epeiche", "Pic épeiche", "oiseau", "Dendrocopos major", "Great spotted woodpecker"),
    ("pic-vert", "Pic vert", "oiseau", "Picus viridis", "European green woodpecker"),
    ("troglodyte-mignon", "Troglodyte mignon", "oiseau", "Troglodytes troglodytes", "Eurasian wren"),
    ("rougequeue-noir", "Rougequeue noir", "oiseau", "Phoenicurus ochruros", "Black redstart"),
    ("sittelle-torchepot", "Sittelle torchepot", "oiseau", "Sitta europaea", "Eurasian nuthatch"),
    ("grimpereau-des-jardins", "Grimpereau des jardins", "oiseau", "Certhia brachydactyla",
     "Short-toed treecreeper"),
    ("verdier-d-europe", "Verdier d'Europe", "oiseau", "Chloris chloris", "European greenfinch"),
    ("chardonneret-elegant", "Chardonneret élégant", "oiseau", "Carduelis carduelis",
     "European goldfinch"),
    ("tarin-des-aulnes", "Tarin des aulnes", "oiseau", "Spinus spinus", "Eurasian siskin"),
    ("grosbec-casse-noyaux", "Grosbec casse-noyaux", "oiseau", "Coccothraustes coccothraustes",
     "Hawfinch"),
    ("mesange-nonnette", "Mésange nonnette", "oiseau", "Poecile palustris", "Marsh tit"),
    ("mesange-noire", "Mésange noire", "oiseau", "Periparus ater", "Coal tit"),
    ("mesange-a-longue-queue", "Mésange à longue queue", "oiseau", "Aegithalos caudatus",
     "Long-tailed tit"),
    ("moineau-friquet", "Moineau friquet", "oiseau", "Passer montanus", "Eurasian tree sparrow"),
    ("bergeronnette-grise", "Bergeronnette grise", "oiseau", "Motacilla alba", "White wagtail"),
    ("bruant-jaune", "Bruant jaune", "oiseau", "Emberiza citrinella", "Yellowhammer"),
    ("grive-draine", "Grive draine", "oiseau", "Turdus viscivorus", "Mistle thrush"),
    ("pouillot-veloce", "Pouillot véloce", "oiseau", "Phylloscopus collybita", "Common chiffchaff"),
    ("fauvette-a-tete-noire", "Fauvette à tête noire", "oiseau", "Sylvia atricapilla",
     "Eurasian blackcap"),
    ("roitelet-huppe", "Roitelet huppé", "oiseau", "Regulus regulus", "Goldcrest"),
    ("corneille-noire", "Corneille noire", "oiseau", "Corvus corone", "Carrion crow"),
    ("choucas-des-tours", "Choucas des tours", "oiseau", "Coloeus monedula", "Western jackdaw"),
    ("pigeon-biset", "Pigeon biset", "oiseau", "Columba livia", "Rock dove"),
    ("faisan-de-colchide", "Faisan de Colchide", "oiseau", "Phasianus colchicus", "Common pheasant"),
    ("chouette-hulotte", "Chouette hulotte", "oiseau", "Strix aluco", "Tawny owl"),
    ("epervier-d-europe", "Épervier d'Europe", "oiseau", "Accipiter nisus", "Eurasian sparrowhawk"),
    ("campagnol-roussatre", "Campagnol roussâtre", "mammifere", "Myodes glareolus", "Bank vole"),
    ("campagnol-des-champs", "Campagnol des champs", "mammifere", "Microtus arvalis", "Common vole"),
    ("crocidure-musette", "Crocidure musette", "mammifere", "Crocidura russula",
     "Greater white-toothed shrew"),
    ("rat-surmulot", "Rat surmulot", "mammifere", "Rattus norvegicus", "Brown rat"),
    ("lerot", "Lérot", "mammifere", "Eliomys quercinus", "Garden dormouse"),
    ("taupe", "Taupe d'Europe", "mammifere", "Talpa europaea", "European mole"),
    ("belette", "Belette", "mammifere", "Mustela nivalis", "Least weasel"),
    ("fouine", "Fouine", "mammifere", "Martes foina", "Beech marten"),
    ("blaireau", "Blaireau européen", "mammifere", "Meles meles", "European badger"),
    ("lapin-de-garenne", "Lapin de garenne", "mammifere", "Oryctolagus cuniculus",
     "European rabbit"),
    ("lievre-d-europe", "Lièvre d'Europe", "mammifere", "Lepus europaeus", "European hare"),
    ("chevreuil", "Chevreuil", "mammifere", "Capreolus capreolus", "Roe deer"),
    ("sanglier", "Sanglier", "mammifere", "Sus scrofa", "Wild boar"),
    ("chien", "Chien", "mammifere", "Canis familiaris", "Domestic dog"),
    ("crapaud-commun", "Crapaud commun", "autre", "Bufo bufo", "Common toad"),
    ("lezard-des-murailles", "Lézard des murailles", "autre", "Podarcis muralis",
     "Common wall lizard"),
]


def split_names(text: str) -> list:
    """« A; B » → ["A", "B"] (noms séparés par des points-virgules)."""
    return [n for n in (" ".join(part.split()) for part in str(text or "").split(";")) if n]


def tidy_latin(text: str) -> str:
    """Écriture des noms scientifiques : genre avec majuscule, le reste en
    minuscules (« lacerta  BILINEATA » → « Lacerta bilineata »)."""
    return "; ".join(n[:1].upper() + n[1:].lower() for n in split_names(text))[:120]


def same_names(a: str, b: str) -> bool:
    """Mêmes noms latins, sans tenir compte de la casse ni des espaces."""
    return [n.lower() for n in split_names(a)] == [n.lower() for n in split_names(b)]


def bioclip_labels(latin: str, english: str) -> list:
    """Textes décrivant une espèce pour BioCLIP 2 : « Nom latin (nom anglais) »
    pour chaque nom latin ; le nom anglais est facultatif."""
    lat, eng = split_names(latin), split_names(english)
    return [f"{name} ({eng[i]})" if i < len(eng) else name for i, name in enumerate(lat)]


class SpeciesError(ValueError):
    pass


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:48]


class SpeciesStore:
    """Espèces enregistrées dans la base des passages (events.db).

    Les colonnes latin et english (version 6.2) sont ajoutées aux bases
    existantes par la migration de Storage.__init__."""

    COLUMNS = "key, name, grp, builtin, latin, english"

    def __init__(self, storage):
        self.storage = storage
        self._lock = threading.Lock()
        sql = storage._sql
        sql("""CREATE TABLE IF NOT EXISTS species (
                 key TEXT PRIMARY KEY, name TEXT NOT NULL, grp TEXT NOT NULL,
                 builtin INTEGER NOT NULL DEFAULT 0,
                 latin TEXT NOT NULL DEFAULT '', english TEXT NOT NULL DEFAULT '')""")
        if not sql("SELECT COUNT(*) FROM species", fetch=True)[0][0]:
            for row in DEFAULT_SPECIES:
                self._insert(row, builtin=True)
        # Marquages des versions 3 à 5 : « mouse » et « other »
        sql("UPDATE events SET tag='souris' WHERE tag='mouse'")
        sql("UPDATE events SET tag='autre' WHERE tag='other'")
        defaults = {row[0]: row for row in DEFAULT_SPECIES}
        for key in ("souris", "autre"):
            if not self.exists(key):
                self._insert(defaults[key], builtin=True)

    def _insert(self, row, builtin: bool):
        key, name, grp, latin, english = row
        self.storage._sql(f"INSERT INTO species ({self.COLUMNS}) VALUES (?,?,?,?,?,?)",
                          (key, name, grp, int(builtin), latin, english))

    def list(self) -> list:
        """Espèces avec leur nombre de passages marqués (hors passages supprimés).
        Le nom anglais n'est pas renvoyé : il ne s'affiche pas."""
        rows = self.storage._sql(
            "SELECT s.key, s.name, s.grp, s.builtin, s.latin, "
            "(SELECT COUNT(*) FROM events e WHERE e.tag=s.key AND e.deleted=0) "
            "FROM species s", fetch=True)
        order = list(GROUPS)
        rows.sort(key=lambda r: (order.index(r[2]) if r[2] in order else 9,
                                 r[0] not in ("oiseau", "autre"), r[1].lower()))
        rank = {row[0]: i for i, row in enumerate(DEFAULT_SPECIES)}
        # rank : ordre de la liste de départ (espèces les plus courantes d'abord),
        # utilisé pour proposer les raccourcis avant que des passages soient marqués
        return [{"key": k, "name": n, "group": g, "builtin": bool(b), "latin": lat,
                 "count": c, "rank": rank.get(k, len(rank))}
                for k, n, g, b, lat, c in rows]

    def names(self) -> dict:
        names = dict(SPECIAL)
        names.update({k: n for k, n, *_ in self.storage._sql(
            "SELECT key, name FROM species", fetch=True)})
        return names

    def exists(self, key: str) -> bool:
        return bool(self.storage._sql("SELECT 1 FROM species WHERE key=?", (key,), fetch=True))

    def valid_tag(self, tag) -> bool:
        return isinstance(tag, str) and (tag in SPECIAL or self.exists(tag))

    # ------------------------------------------- identification automatique
    def candidates(self) -> list:
        """Espèces candidates pour BioCLIP 2 : celles de la liste qui ont un nom
        latin, puis les espèces de référence absentes de la liste.
        Renvoie [(texte, clé, dans_la_liste)] ; une espèce à plusieurs noms
        latins donne plusieurs textes de même clé."""
        out, seen = [], set()
        for key, latin, english in self.storage._sql(
                "SELECT key, latin, english FROM species WHERE latin!='' ORDER BY key",
                fetch=True):
            for label in bioclip_labels(latin, english):
                out.append((label, key, True))
            seen.update(n.lower() for n in split_names(latin))
        for key, _name, _grp, latin, english in REFERENCE_SPECIES:
            if self.exists(key) or any(n.lower() in seen for n in split_names(latin)):
                continue
            for label in bioclip_labels(latin, english):
                out.append((label, key, False))
        return out

    @staticmethod
    def reference(key: str):
        """Espèce de référence (dictionnaire) ou None."""
        for row in REFERENCE_SPECIES:
            if row[0] == key:
                return {"key": row[0], "name": row[1], "group": row[2], "latin": row[3]}
        return None

    @staticmethod
    def _match_reference(name: str, latin: str):
        """Espèce de référence ou de départ correspondant à un nom français ou latin."""
        name_k, latin_k = slugify(name), [n.lower() for n in split_names(latin)]
        for row in REFERENCE_SPECIES + DEFAULT_SPECIES:
            if not row[3]:
                continue
            if (name_k and slugify(row[1]) == name_k) or \
                    any(n.lower() in latin_k for n in split_names(row[3])):
                return row
        return None

    # ------------------------------------------------------------ édition
    def add(self, name: str, group: str, latin: str = "", reference: str = "") -> dict:
        """Ajoute une espèce. reference : clé d'une espèce de référence (choisie
        dans une proposition de l'identification) dont tout est repris.
        Si le nom français ou latin correspond à une espèce connue, son nom
        latin et son nom anglais sont repris aussi."""
        ref = None
        if reference:
            ref = next((r for r in REFERENCE_SPECIES if r[0] == reference), None)
            if ref is None:
                raise SpeciesError("espèce de référence inconnue")
            name, group, latin = ref[1], ref[2], ref[3]
        name = " ".join(str(name or "").split())[:60]
        latin = tidy_latin(latin)
        if not name:
            raise SpeciesError("nom d'espèce vide")
        if group not in GROUPS:
            raise SpeciesError("groupe inconnu")
        english = ""
        match = ref or self._match_reference(name, latin)
        if match and (not latin or same_names(latin, match[3])):
            latin, english = match[3], match[4]
        base = (ref[0] if ref else slugify(name)) or "espece"
        if base in SPECIAL or not KEY_RE.match(base):
            base = "espece-" + base
        with self._lock:
            for row in self.storage._sql("SELECT key, name FROM species", fetch=True):
                if row[1].lower() == name.lower():
                    raise SpeciesError(f"« {row[1]} » existe déjà")
            key, n = base, 2
            while self.exists(key):
                key, n = f"{base}-{n}", n + 1
            self._insert((key, name, group, latin, english), builtin=False)
        return {"key": key, "name": name, "group": group, "builtin": False,
                "latin": latin, "count": 0}

    def set_latin(self, key: str, latin: str) -> dict:
        """Change le nom latin d'une espèce. Le nom anglais suit : repris d'une
        espèce connue de même nom latin, sinon effacé (il ne vaudrait plus)."""
        rows = self.storage._sql("SELECT name, latin FROM species WHERE key=?", (key,),
                                 fetch=True)
        if not rows:
            raise SpeciesError("espèce inconnue")
        if key in ("oiseau", "autre"):
            raise SpeciesError("cette catégorie générale n'a pas de nom latin")
        latin = tidy_latin(latin)
        english = ""
        match = self._match_reference("", latin) if latin else None
        if match and same_names(latin, match[3]):
            latin, english = match[3], match[4]
        self.storage._sql("UPDATE species SET latin=?, english=? WHERE key=?",
                          (latin, english, key))
        return {"key": key, "latin": latin}

    def delete(self, key: str):
        used = self.storage._sql("SELECT COUNT(*) FROM events WHERE tag=?", (key,), fetch=True)[0][0]
        if used:
            raise SpeciesError(f"espèce utilisée par {used} passage(s)")
        self.storage._sql("DELETE FROM species WHERE key=?", (key,))


# Sous-groupe statistique du référentiel. Un mammifère inconnu ne devient
# jamais un rongeur par son horaire ou par une suggestion de l’IA.
RODENTS = {"souris", "ecureuil-roux", "campagnol-roussatre",
           "campagnol-des-champs", "rat-surmulot", "lerot"}
RODENT_NAMES = {part.casefold() for key, _, _, latin, _ in DEFAULT_SPECIES + REFERENCE_SPECIES
                if key in RODENTS for part in split_names(latin)}


def activity_groups(species):
    groups = {}
    for key, group, latin in species:
        names = {name.casefold() for name in split_names(latin)}
        if group == "oiseau":
            groups[key] = "oiseaux"
        elif group == "mammifere" and (key in RODENTS or (names and names <= RODENT_NAMES)):
            groups[key] = "rongeurs"
        else:
            groups[key] = "autres"
    groups[""] = "non_identifies"
    return groups
