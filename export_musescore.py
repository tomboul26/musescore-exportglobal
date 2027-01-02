#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Export global — plugin for MuseScore Studio 4 / plugin pour MuseScore Studio 4
# Copyright (c) 2026 Thomas Boulenger — MIT licence (see LICENSE / voir le fichier LICENSE)
"""
Export global MuseScore 4 (PDF conducteur + parties, PNG, MIDI, MP3)
avec génération de parties « dérivées » transposées pour d'autres instruments.

Principe :
  1. On prend le .mscz (argument, ou le plus récemment enregistré dans DOSSIER_ARRANGEMENTS).
  2. Dans une COPIE TEMPORAIRE, chaque voix listée dans parties_config.json est dupliquée
     vers un nouvel instrument (transposition + clef), masqué dans le conducteur.
  3. MuseScore est lancé en ligne de commande (sans fenêtre) :
       - sur l'original  : PNG, MIDI, MP3 du conducteur
       - sur la copie    : PDF du conducteur, de TOUTES les parties (y compris dérivées)
                           et un PDF unique « conducteur + parties »
  4. La copie temporaire est supprimée. Le fichier d'origine n'est jamais modifié.

Aucune dépendance : Python 3.8+ suffit.
Interface en français ou en anglais selon la langue de MuseScore
(réglage "langue" de parties_config.json : "auto", "fr" ou "en").

voir https://musescore.org/en/project/export-global-score-parts-transposed-parts-one-click-pdf-png-midi-mp3
forum : https://musescore.org/en/node/396303 https://musescore.org/en/node/396305
GIT : https://github.com/tomboul26/musescore-exportglobal

"""

import base64
import copy
from fractions import Fraction
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import struct
import zipfile
import xml.etree.ElementTree as ET

ICI = os.path.dirname(os.path.abspath(__file__))
FICHIER_CONFIG = os.path.join(ICI, "parties_config.json")


# ---------------------------------------------------------------------------
#  Langue de l'interface / interface language
# ---------------------------------------------------------------------------
def langue_systeme():
    """Langue du système (Windows : langue de l'interface utilisateur)."""
    try:
        if platform.system() == "Windows":
            import ctypes
            import locale
            code = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return (locale.windows_locale.get(code) or "en")[:2]
    except Exception:
        pass
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        v = os.environ.get(var)
        if v and v not in ("C", "POSIX"):
            return v[:2].lower()
    try:
        import locale
        return (locale.getlocale()[0] or "en")[:2].lower()
    except Exception:
        return "en"


def langue_musescore():
    """Langue choisie dans MuseScore (Préférences > Général > Langue), lue dans MuseScore4.ini."""
    systeme = platform.system()
    if systeme == "Windows":
        bases = [os.path.join(os.environ.get("APPDATA", ""), "MuseScore")]
    elif systeme == "Darwin":
        bases = [os.path.expanduser("~/Library/Preferences/MuseScore"),
                 os.path.expanduser("~/Library/Preferences/org.musescore")]
    else:
        bases = [os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "MuseScore")]
    for b in bases:
        try:
            with open(os.path.join(b, "MuseScore4.ini"), encoding="utf-8", errors="replace") as f:
                for ligne in f:
                    m = re.match(r"\s*language\s*=\s*(\S+)", ligne)
                    if m:
                        v = m.group(1).strip().lower()
                        return None if v in ("system", "") else v[:2]
        except OSError:
            continue
    return None


def choisir_langue():
    try:
        with open(FICHIER_CONFIG, encoding="utf-8") as f:
            reglage = str(json.load(f).get("langue", "auto")).lower()
    except Exception:
        reglage = "auto"
    if reglage in ("fr", "en"):
        return reglage
    lg = langue_musescore() or langue_systeme()
    return "fr" if lg == "fr" else "en"


LANGUE = choisir_langue()
try:                                    # clé dans le nom des parties transposées (« Tuba Bb clef de sol »)
    with open(FICHIER_CONFIG, encoding="utf-8") as _f:
        CLEF_DANS_NOM = bool(json.load(_f).get("clef_dans_nom", True))
except Exception:
    CLEF_DANS_NOM = True


def T(fr, en):
    """Texte dans la langue de l'interface."""
    return fr if LANGUE == "fr" else en

# ---------------------------------------------------------------------------
#  Théorie : transpositions
# ---------------------------------------------------------------------------
# Intervalle ÉCRIT au-dessus du son réel (degrés diatoniques, demi-tons)
TONALITES = {
    "ut": (0, 0),
    "sib": (1, 2),    # seconde majeure  (trompette, clarinette, sax ténor -> octave 1)
    "la": (2, 3),     # tierce mineure   (clarinette en La)
    "mib": (5, 9),    # sixte majeure    (sax alto ; sax baryton/tuba Mib -> octave 1)
    "fa": (4, 7),     # quinte juste     (cor en Fa)
    "sol": (3, 5),    # quarte juste     (flûte alto en Sol)
}
ALIAS_TONALITES = {"do": "ut", "c": "ut", "bb": "sib", "b": "sib", "eb": "mib", "f": "fa",
                   "a": "la", "g": "sol"}
_FIFTHS_OF_STEP = [0, 2, 4, -1, 1, 3, 5]   # 1re, 2de M, 3ce M, 4te J, 5te J, 6te M, 7e M
_SEMIS_OF_STEP = [0, 2, 4, 5, 7, 9, 11]


def interval_en_quintes(diat, chrom):
    """Décalage sur le cycle des quintes (tpc) pour un intervalle ascendant."""
    octaves, step = divmod(diat, 7)
    alteration = chrom - (12 * octaves + _SEMIS_OF_STEP[step])
    return _FIFTHS_OF_STEP[step] + 7 * alteration


def transposer_tpc(tpc, delta):
    t = tpc + delta
    while t > 33:
        t -= 12
    while t < -1:
        t += 12
    return t


def transposer_armure(cle, delta):
    k = cle + delta
    while k > 7:
        k -= 12
    while k < -7:
        k += 12
    # éviter les armures à 7 altérations quand une équivalente plus simple existe
    if k == 7:
        k = -5
    elif k == -7:
        k = 5
    return k


# ---------------------------------------------------------------------------
#  Configuration
# ---------------------------------------------------------------------------
# Les parties dérivées sont décrites DANS la partition, via
#   Fichier > Propriétés de la partition > Nouvelle propriété
#   nom    : parties Trombone          (« parties » + nom exact de l'instrument)
#   valeur : Sib fa ; Ut sol +1        (tonalité, clé, décalage d'octave)
#            Sax alto = Mib sol        (« Nom = ... » pour imposer le nom de la partie)
# À défaut : fichier "<partition>.parties.json" à côté du .mscz, puis section
# "voix" de parties_config.json (valeurs par défaut).

CLES = {"g": "G", "sol": "G", "f": "F", "fa": "F", "c3": "C3", "ut3": "C3",
        "c4": "C4", "ut4": "C4", "c1": "C1", "ut1": "C1",
        # clés avec indication d'octave (contrebasses…) : les notes apparaissent plus haut sur la portée
        "g8vb": "G8vb", "sol8": "G8vb", "sol8vb": "G8vb",
        "f8vb": "F8vb", "fa8": "F8vb", "fa8vb": "F8vb",
        "g15mb": "G15mb", "sol15": "G15mb", "sol15mb": "G15mb",
        "f15mb": "F15mb", "fa15": "F15mb", "fa15mb": "F15mb",
        # noms anglais
        "treble": "G", "bass": "F"}
NOMS_CLES = T({"G": "clef de sol", "F": "clef de fa", "C3": "clef d'ut 3", "C4": "clef d'ut 4",
               "C1": "clef d'ut 1", "G8vb": "clef de sol 8", "F8vb": "clef de fa 8",
               "G15mb": "clef de sol 15", "F15mb": "clef de fa 15"},
              {"G": "treble clef", "F": "bass clef", "C3": "alto clef", "C4": "tenor clef",
               "C1": "soprano clef", "G8vb": "treble clef 8vb", "F8vb": "bass clef 8vb",
               "G15mb": "treble clef 15mb", "F15mb": "bass clef 15mb"})
# famille de clef pour le nom des fichiers (« Basse Bb clef de sol », "Tuba Bb treble clef")
FAMILLE_CLE_FR = {"G": "clef de sol", "G8vb": "clef de sol", "G15mb": "clef de sol",
                  "F": "clef de fa", "F8vb": "clef de fa", "F15mb": "clef de fa",
                  "C1": "clef d'ut 1", "C3": "clef d'ut 3", "C4": "clef d'ut 4"}
FAMILLE_CLE_EN = {"G": "treble clef", "G8vb": "treble clef", "G15mb": "treble clef",
                  "F": "bass clef", "F8vb": "bass clef", "F15mb": "bass clef",
                  "C1": "soprano clef", "C3": "alto clef", "C4": "tenor clef"}
FAMILLE_CLE = T(FAMILLE_CLE_FR, FAMILLE_CLE_EN)
TON_EN = {"ut": "C", "sib": "Bb", "mib": "Eb", "fa": "F", "la": "A", "sol": "G"}


def nom_complet(base, ton, cle):
    """« Basse » + Sib + sol15 -> « Basse Bb clef de sol »."""
    if not CLEF_DANS_NOM:                # réglage "clef_dans_nom": false -> « Trumpet C »
        mots = [sans_accent(m) for m in base.split()]
        if TON_EN[ton].lower() in mots or ton in mots:
            return base
        return "%s %s" % (base, TON_EN[ton])
    mots = [sans_accent(m) for m in base.split()]
    ton_present = TON_EN[ton].lower() in mots or ton in mots      # « Basse Bb » : tonalité déjà dans le nom
    # clé déjà dans le nom, en français ou en anglais (« Eupho Bb clef de Sol », "Tuba treble clef")
    cle_presente = any(x.get(cle, "#").lower() in base.lower() for x in (FAMILLE_CLE_FR, FAMILLE_CLE_EN))
    morceaux = ([] if ton_present else [TON_EN[ton]]) + ([] if cle_presente else [FAMILLE_CLE.get(cle, cle)])
    return " ".join([base] + morceaux)
# décalage visuel (en demi-tons) introduit par les clés à indication d'octave, et clé de base
DECALAGE_CLE = {"G8vb": (12, "G"), "F8vb": (12, "F"), "G15mb": (24, "G"), "F15mb": (24, "F")}


def sans_accent(s):
    return (s.lower().replace("é", "e").replace("è", "e").replace("û", "u")
            .replace("♭", "b").strip())


def analyser_propriete(instrument, valeur):
    """'Sib fa ; Ut sol +1 ; Sax alto = Mib sol' -> liste de dérivées."""
    resultat = []
    for morceau in re.split(r"[;|\n]+", valeur):
        morceau = morceau.strip()
        if not morceau:
            continue
        nom = None
        if "=" in morceau:
            nom, morceau = [x.strip() for x in morceau.split("=", 1)]
        ton, cle, octave, basse = None, "G", 0, None
        apres_basse = False
        for mot in morceau.replace(",", " ").split():
            m = sans_accent(mot)
            if apres_basse and hauteur_note(m) is not None:            # « basse mib1 » : note la plus grave
                basse = hauteur_note(m)
                apres_basse = False
                continue
            apres_basse = False
            if m == "basse":                      # pas « bass » : clé de fa en anglais
                basse = LIMITE_BASSE
                apres_basse = True
            elif ton is None and ALIAS_TONALITES.get(m, m) in TONALITES:   # 1er mot = tonalité
                ton = ALIAS_TONALITES.get(m, m)
            elif m in CLES:                          # ensuite « sol », « fa »… = clé
                cle = CLES[m]
            elif re.fullmatch(r"[+-]\d", m):
                octave = int(m)
            elif m in ("cle", "clef", "de", "d'", "en", "octave", "oct", "in"):
                pass
            else:
                raise SystemExit(T("Propriété « %s » : mot non compris « %s »",
                                   "Property \"%s\": word not understood \"%s\"") % (instrument, mot))
        if not ton:
            raise SystemExit(T("Propriété « %s » : tonalité manquante dans « %s »",
                               "Property \"%s\": key missing in \"%s\"") % (instrument, morceau))
        # nom donné dans la propriété (« Sax alto = Mib sol ») : gardé tel quel ;
        # sinon nom de l'instrument complété par la tonalité et la clé
        nom = nom if nom else nom_complet(instrument, ton, cle)
        d = {"nom": nom, "tonalite": ton, "octave": octave, "clef": cle}
        if basse is not None:
            d["basse"] = basse
        resultat.append(d)
    return resultat


# ---------------------------------------------------------------------------
#  Transposition « basse » : octave de base, sauf les phrases trop graves
# ---------------------------------------------------------------------------
LIMITE_BASSE = 37            # note réelle la plus grave par défaut : Db2 (sib grave écrit du sax baryton)
PLANCHER_VENTS = 28          # E1 : plus grave que tout instrument à vent courant (sax basse : Ab1, tuba : E1)
SIB_GRAVE_SAX = 58           # sib grave ÉCRIT de tous les saxophones (Bb3)


def est_saxophone(d):
    """sax (d'après le nom), ou « baryton » en Mib = sax baryton (le baryton cuivre est en Sib)"""
    nom = sans_accent(d.get("nom", ""))
    return "sax" in nom or ("baryton" in nom and d.get("tonalite") == "mib")
_PC_FR = {"do": 0, "re": 2, "mi": 4, "fa": 5, "sol": 7, "la": 9, "si": 11}
_PC_EN = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
_ALT = {"": 0, "#": 1, "b": -1, "x": 2, "bb": -2}


# basses (tuba, sousaphone, basse électrique…) : note la plus grave jouable = mi grave réel (E1),
# et écart habituel entre note écrite et son réel selon la tonalité et la clé de la partie
MI_GRAVE_BASSE = 28
ECRITURE_BASSE = {("sib", "F"): 14,      # basse Sib clé de fa : neuvième majeure au-dessus
                  ("sib", "G"): 26,      # basse Sib clé de sol : deux octaves et une seconde
                  ("ut", "F"): 0,        # basse en Ut clé de fa : sons réels
                  ("ut", "G"): 12}       # basse en Ut clé de sol : une octave au-dessus


def est_basse(d):
    """basse cuivre ou électrique d'après le nom (pas le sax, la clarinette basse, le baryton…)"""
    nom = sans_accent(d.get("nom", "")).lower()
    if any(x in nom for x in ("sax", "clarinet", "baryton", "bariton", "eupho", "tromb", "flute")):
        return False
    return any(x in nom for x in ("basse", "bass", "tuba", "sousa", "helicon", "soubasse"))


def hauteur_note(mot):
    """« réb1 » (do3 = do central) ou « Db2 » (C4 = do central) -> hauteur MIDI, sinon None."""
    m = re.fullmatch(r"(do|re|mi|fa|sol|la|si)(#|bb|b|x)?(-?\d)", mot)
    if m:
        return 12 * (int(m.group(3)) + 2) + _PC_FR[m.group(1)] + _ALT[m.group(2) or ""]
    m = re.fullmatch(r"([a-g])(#|bb|b|x)?(-?\d)", mot)
    if m:
        return 12 * (int(m.group(3)) + 1) + _PC_EN[m.group(1)] + _ALT[m.group(2) or ""]
    return None


def nom_hauteur(midi):
    if LANGUE == "fr":
        return ["do", "réb", "ré", "mib", "mi", "fa", "fa#", "sol", "lab", "la", "sib", "si"][midi % 12] + str(midi // 12 - 2)
    return ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"][midi % 12] + str(midi // 12 - 1)


_DUREES = {"long": Fraction(4), "breve": Fraction(2), "whole": Fraction(1), "half": Fraction(1, 2),
           "quarter": Fraction(1, 4), "eighth": Fraction(1, 8), "16th": Fraction(1, 16),
           "32nd": Fraction(1, 32), "64th": Fraction(1, 64), "128th": Fraction(1, 128)}
_NOTES_ORNEMENT = {"acciaccatura", "appoggiatura", "grace4", "grace16", "grace32",
                   "grace8after", "grace16after", "grace32after"}
REPERES_OCTAVE = {"O+": "haut", "O-": "bas", "O": None}


def parcourir_portee(staff):
    """Accords et silences de chaque voix, dans l'ordre, avec leur position (mesure, temps),
    et repères d'octave (textes de portée « O+ », « O- », « O »)."""
    voix, reperes = {}, []
    numero = 0
    mesures = [x for x in staff.findall("Measure")
               if x.find("multiMeasureRest") is None]      # pause multi-mesures d'une partie : doublon
    for idx, mesure in enumerate(mesures):
        if mesure.find("irregular") is None:           # mesure exclue de la numérotation
            numero += 1
        for iv, v in enumerate(mesure.findall("voice")):
            t, tuplets = Fraction(0), []
            for el in list(v):
                no = (idx, t, max(1, numero))           # position : ordre, temps, n° affiché
                if el.tag == "location" and el.findtext("fractions"):
                    t += Fraction(el.findtext("fractions"))
                elif el.tag == "Tuplet":
                    tuplets.append(Fraction(int(el.findtext("normalNotes")), int(el.findtext("actualNotes"))))
                elif el.tag == "endTuplet" and tuplets:
                    tuplets.pop()
                elif el.tag == "StaffText":
                    texte = re.sub(r"\s", "", "".join(el.find("text").itertext()) if el.find("text") is not None else "")
                    texte = texte.upper().replace("0", "O")
                    if texte in REPERES_OCTAVE:
                        reperes.append((no, REPERES_OCTAVE[texte], el, v))
                elif el.tag in ("Chord", "Rest"):
                    if el.tag == "Chord" and any(el.find(g) is not None for g in _NOTES_ORNEMENT):
                        d = Fraction(0)
                    elif el.findtext("durationType") == "measure":
                        d = Fraction(el.findtext("duration") or "1")
                    else:
                        d = _DUREES.get(el.findtext("durationType"), Fraction(1, 4))
                        d *= 2 - Fraction(1, 2 ** int(el.findtext("dots") or 0))
                        for r in tuplets:
                            d *= r
                    voix.setdefault(iv, []).append((no, el if el.tag == "Chord" else None))
                    t += d
    reperes.sort(key=lambda x: x[0])
    return voix, reperes


def lie_au_suivant(accord):
    for n in accord.findall("Note"):
        if n.find("Tie") is not None:
            return True
        for sp in n.findall("Spanner"):
            if sp.get("type") == "Tie" and sp.find("next") is not None:
                return True
    return False


def debuts_sections(staff):
    """Mesures (ordre, comme parcourir_portee) qui commencent une section : repère, segno/coda,
    barre de reprise, ou mesure qui suit une double barre, une reprise ou un saut (D.S.…)."""
    mesures = [x for x in staff.findall("Measure") if x.find("multiMeasureRest") is None]
    res = set()
    for idx, m in enumerate(mesures):
        tags = {el.tag for el in m.iter()}
        debut = m.find("startRepeat") is not None or bool(tags & {"RehearsalMark", "Marker"}) \
            or any(el.tag == "SystemText" and el.find("frameType") is not None for el in m.iter())
        if idx:
            prec = mesures[idx - 1]
            debut = debut or prec.find("endRepeat") is not None or any(
                el.tag == "Jump" or (el.tag == "BarLine" and el.findtext("subtype") not in (None, "normal"))
                for el in prec.iter())
        if debut:
            res.add(idx)
    return res


def choisir_octaves(staff, limite, sections=None):
    """Choisit, accord par accord, l'octave de base (0) ou une octave au-dessus (1).
    Automatique : le plus bas possible, en changeant d'octave de préférence sur un silence et
    jamais sur une note liée ; un début de section (repère, double barre, reprise) est le meilleur
    endroit pour changer de registre. Repères jusqu'au repère suivant : O+ octave haute,
    O- octave de base (seules les notes trop graves montent, une par une), O automatique.
    sections : débuts de section supplémentaires (portée du haut du conducteur).
    -> (accords à monter [(mesure, accord)], alertes, éléments repères)"""
    voix, reperes = parcourir_portee(staff)
    sections = debuts_sections(staff) | set(sections or ())
    COUT_HAUT, BASCULE_SILENCE, BASCULE_LIE = 1, 5, 10
    # coût d'un changement d'octave selon l'intervalle qu'il crée avec la note précédente :
    # - unisson ou seconde (la note grave d'un saut d'octave rejoint sa voisine) : presque gratuit,
    #   seules les notes du saut montent et la phrase reste à sa hauteur ;
    # - jusqu'à la quarte : comme sur un silence ;
    # - sixte ou plus (le changement crée un grand saut au milieu de la phrase) : très cher.
    BASCULE_SAUT, BASCULE_PROCHE, BASCULE_GRAND_SAUT = 1, 5, 20
    INF = float("inf")
    hautes, trop_bas = [], set()
    for evts in voix.values():
        accords, silence, lie, prec_pos = [], False, False, None
        for pos, ch in evts:
            if ch is None:
                silence = True
                continue
            if not ch.findall("Note"):
                continue
            mode = None
            for rp, md, _, _ in reperes:
                if rp <= pos:
                    mode = md
            repere_ici = any((prec_pos is None or rp > prec_pos) and rp <= pos for rp, _, _, _ in reperes) \
                or (prec_pos is not None and any(prec_pos[0] < sx <= pos[0] for sx in sections))
            bas = min(int(n.findtext("pitch")) for n in ch.findall("Note"))
            accords.append((pos, ch, silence, lie, mode, repere_ici, bas))
            silence, lie, prec_pos = False, lie_au_suivant(ch), pos
        if not accords:
            continue
        # programmation dynamique sur les deux octaves possibles
        cout, retour = [0.0, 0.0], []
        for i, (pos, ch, silence, lie, mode, repere_ici, bas) in enumerate(accords):
            possible = [bas >= limite and mode != "haut", mode != "bas" or bas < limite]
            nouveau, r = [INF, INF], [0, 0]
            for k in (0, 1):
                if not possible[k]:
                    continue
                for j in (0, 1):
                    if i and j != k:
                        ecart = abs(bas + 12 * k - (accords[i - 1][6] + 12 * j))   # intervalle une fois transposé
                        if lie:
                            bascule = INF
                        elif repere_ici:
                            bascule = 0
                        elif ecart <= 2:
                            bascule = BASCULE_SAUT
                        elif silence or ecart <= 5:
                            bascule = BASCULE_SILENCE if silence else BASCULE_PROCHE
                        else:
                            bascule = BASCULE_GRAND_SAUT if ecart >= 9 else BASCULE_LIE
                    else:
                        bascule = 0
                    c = cout[j] + bascule + COUT_HAUT * k
                    if c < nouveau[k]:
                        nouveau[k], r[k] = c, j
            if nouveau == [INF, INF]:            # note liée qui ne peut pas suivre : on monte quand même
                nouveau, r = [INF, min(cout)], [0, 0 if cout[0] <= cout[1] else 1]
            cout = nouveau
            retour.append(r)
        k = 0 if cout[0] <= cout[1] else 1
        for i in range(len(accords) - 1, -1, -1):
            pos, ch, _, _, mode, _, bas = accords[i]
            if k:
                hautes.append((pos[2], ch))
                if mode == "bas":
                    trop_bas.add(pos[2])
            k = retour[i][k]
    alertes = []                       # O- : notes trop graves montées une par une, c'est voulu
    return hautes, alertes, [(el, v) for _, _, el, v in reperes]


def zones_mesures(numeros):
    """[1,2,3,7,8] -> « m1–3, m7–8 »"""
    numeros = sorted(set(numeros))
    zones = []
    for n in numeros:
        if zones and n == zones[-1][1] + 1:
            zones[-1][1] = n
        else:
            zones.append([n, n])
    return ", ".join("m%d" % a if a == b else "m%d–%d" % (a, b) for a, b in zones)


ERREURS_PROPRIETES = []


def lire_proprietes_partition(chemin_mscz):
    """Propriétés de la partition nommées « parties <instrument> » ou simplement « <instrument> »."""
    voix = {}
    with zipfile.ZipFile(chemin_mscz) as z:
        racine = ET.fromstring(z.read(fichier_principal(z)))
        lire_noms_extraits(z)
    score = racine.find("Score")
    instruments = set()
    for p in score.findall("Part"):
        instruments.update(n.lower() for n in noms_possibles(p))
    for mt in score.findall("metaTag"):
        nom = (mt.get("name") or "").strip()
        valeur = (mt.text or "").strip()
        if not valeur:
            continue
        m = re.match(r"(?i)(?:parties?|parts?)\s*[:\-]?\s+(.+)$", nom)
        if m:
            instrument = m.group(1).strip()
        elif nom.lower() in instruments:
            instrument = nom
        else:
            continue
        try:
            voix[instrument] = analyser_propriete(instrument, valeur)
        except SystemExit as e:
            ERREURS_PROPRIETES.append(str(e))
    return voix


def charger_config(chemin_partition):
    with open(FICHIER_CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)
    if cfg.get("formats_v", 1) < 2:        # ancien réglage : « pdf » voulait dire « tout en PDF »
        cfg["formats"] = ["pdfunique" if x == "pdf" else x for x in cfg.get("formats", [])]
    voix = lire_proprietes_partition(chemin_partition)
    if voix:
        cfg["voix"] = voix
        cfg["source_voix"] = T("propriétés de la partition", "score properties")
        return cfg
    perso = os.path.splitext(chemin_partition)[0] + ".parties.json"
    if os.path.isfile(perso):
        with open(perso, encoding="utf-8") as f:
            cfg["voix"] = json.load(f).get("voix", {})
        cfg["source_voix"] = os.path.basename(perso)
        return cfg
    cfg["source_voix"] = T("parties_config.json (valeurs par défaut)", "parties_config.json (defaults)")
    return cfg


def trouver_musescore(cfg):
    if cfg.get("musescore") and os.path.isfile(cfg["musescore"]):
        return cfg["musescore"]
    candidats = []
    systeme = platform.system()
    if systeme == "Windows":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            candidats += [os.path.join(base, "MuseScore 4", "bin", "MuseScore4.exe"),
                          os.path.join(base, "MuseScore Studio 4", "bin", "MuseScore4.exe")]
    elif systeme == "Darwin":
        candidats += ["/Applications/MuseScore 4.app/Contents/MacOS/mscore",
                      "/Applications/MuseScore Studio 4.app/Contents/MacOS/mscore"]
    for nom in ("mscore4portable", "musescore4", "mscore4", "mscore", "musescore"):
        w = shutil.which(nom)
        if w:
            candidats.append(w)
    for c in candidats:
        if os.path.isfile(c):
            return c
    raise SystemExit(T("MuseScore introuvable : indiquez son chemin dans parties_config.json (clé \"musescore\").",
                       "MuseScore not found: set its path in parties_config.json (\"musescore\" key)."))


def fichiers_recents_musescore():
    """Liste des fichiers récents tenue par MuseScore 4 (recent_files.json)."""
    systeme = platform.system()
    if systeme == "Windows":
        base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "MuseScore", "MuseScore4")
    elif systeme == "Darwin":
        base = os.path.expanduser("~/Library/Application Support/MuseScore/MuseScore4")
    else:
        base = os.path.expanduser("~/.local/share/MuseScore/MuseScore4")
    chemin = os.path.join(base, "recent_files.json")
    try:
        with open(chemin, encoding="utf-8") as f:
            liste = json.load(f)
    except Exception:
        return []
    return [x["path"] if isinstance(x, dict) else x for x in liste]


def trouver_partition(cfg, args):
    """Argument = chemin d'un .mscz, ou --nom <nom de la partition> (envoyé par le plugin)."""
    if len(args) >= 2 and args[0] == "--nom":
        nom = args[1]
        candidats = [p for p in fichiers_recents_musescore()
                     if os.path.splitext(os.path.basename(p))[0] == nom
                     and p.lower().endswith(".mscz") and os.path.isfile(p)]
        dossier = os.path.expanduser(cfg.get("dossier_arrangements", ""))
        if os.path.isdir(dossier):
            for racine, dirs, fichiers in os.walk(dossier):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                if nom + ".mscz" in fichiers:
                    candidats.append(os.path.join(racine, nom + ".mscz"))
        if not candidats:
            raise SystemExit(T("Partition « %s.mscz » introuvable.\nEnregistrez-la au moins une fois "
                               "(Fichier > Enregistrer sous) puis relancez.",
                               "Score \"%s.mscz\" not found.\nSave it at least once "
                               "(File > Save as), then run the plugin again.") % nom)
        # le fichier qui vient d'être enregistré est le plus récent
        return max(candidats, key=os.path.getmtime)
    if args:
        return os.path.abspath(args[0])
    raise SystemExit(T("Aucune partition indiquée.", "No score given."))


def attendre_fin_enregistrement(chemin, maxi=15):
    """Le plugin déclenche l'enregistrement juste avant : attendre que le fichier soit stable."""
    prec = None
    for _ in range(maxi * 2):
        try:
            etat = (os.path.getmtime(chemin), os.path.getsize(chemin))
            if etat == prec:
                zipfile.ZipFile(chemin).close()
                return
            prec = etat
        except (OSError, zipfile.BadZipFile):
            prec = None
        time.sleep(0.5)


def fichier_principal(z):
    try:
        cont = ET.fromstring(z.read("META-INF/container.xml"))
        for rf in cont.iter("rootfile"):
            if rf.get("full-path", "").endswith(".mscx"):
                return rf.get("full-path")
    except Exception:
        pass
    return [n for n in z.namelist() if n.endswith(".mscx") and "/" not in n][0]


# ---------------------------------------------------------------------------
#  Fabrication des parties dérivées dans le XML
# ---------------------------------------------------------------------------
# Éléments « système » ou de mise en page à ne pas dupliquer sur les portées dérivées
A_SUPPRIMER = {"VBox", "HBox", "TBox", "FBox", "Clef", "Marker", "Jump", "Tempo",
               "RehearsalMark", "SystemText", "LayoutBreak", "InstrumentChange",
               "eid", "linkedTo"}
SPANNERS_SYSTEME = {"Volta"}


def nettoyer(elem):
    for enfant in list(elem):
        if enfant.tag in A_SUPPRIMER or (enfant.tag == "Spanner" and enfant.get("type") in SPANNERS_SYSTEME):
            elem.remove(enfant)
        else:
            nettoyer(enfant)


def set_tag(parent, tag, texte, apres=None):
    el = parent.find(tag)
    if el is None:
        el = ET.Element(tag)
        idx = len(parent)
        if apres is not None and parent.find(apres) is not None:
            idx = list(parent).index(parent.find(apres)) + 1
        parent.insert(idx, el)
    el.text = str(texte)
    return el


# nom des parties MuseScore (« Clarinette ») -> instrument (« Clarinette en Sib »), lu dans Excerpts/
NOMS_EXTRAITS = {}


def lire_noms_extraits(z):
    """Une propriété peut porter le nom de la partie (onglet) au lieu du nom de l'instrument."""
    NOMS_EXTRAITS.clear()
    for n in z.namelist():
        if not (n.startswith("Excerpts/") and n.endswith(".mscx")):
            continue
        try:
            sc = ET.fromstring(z.read(n)).find("Score")
        except ET.ParseError:
            continue
        parts = sc.findall("Part") if sc is not None else []
        nom = None
        for mt in sc.findall("metaTag") if sc is not None else []:
            if mt.get("name") == "partName" and (mt.text or "").strip():
                nom = mt.text.strip()
        nom = nom or (sc.findtext("name") or "").strip()
        if nom and len(parts) == 1 and parts[0].findtext("trackName"):
            NOMS_EXTRAITS.setdefault(parts[0].findtext("trackName").strip().lower(), []).append(nom)


def noms_possibles(part):
    noms = [part.findtext("trackName"), part.findtext("Instrument/longName"),
            part.findtext("Instrument/trackName")]
    noms = [n.strip() for n in noms if n and n.strip()]
    if noms:
        noms += NOMS_EXTRAITS.get(noms[0].lower(), [])
    return noms


def nom_instrument(part):
    return (part.findtext("Instrument/longName") or part.findtext("trackName") or "?").strip()


def creer_parties_derivees(score, voix_cfg, journal):
    parts = score.findall("Part")
    staves = score.findall("Staff")
    # correspondance part -> liste des numéros de portées (1..n)
    num = 1
    portees_de = {}
    for p in parts:
        n = len(p.findall("Staff"))
        portees_de[p] = list(range(num, num + n))
        num += n
    staff_par_id = {int(s.get("id")): s for s in staves}
    prochain_staff = max(staff_par_id) + 1
    prochain_part = max(int(p.get("id")) for p in parts) + 1
    dernier_staff = staves[-1]

    nouvelles_parts, nouveaux_staffs, controles = [], [], []
    noms_cfg = {k.strip().lower(): v for k, v in voix_cfg.items()}

    for p in parts:
        nom = nom_instrument(p)
        derivees = None
        for cle in noms_possibles(p):
            derivees = derivees or noms_cfg.get(cle.lower())
        if not derivees:
            continue
        if len(portees_de[p]) != 1:
            journal.append(T("  ! « %s » a plusieurs portées : ignoré.", "  ! \"%s\" has several staves: skipped.") % nom)
            continue
        source = staff_par_id[portees_de[p][0]]
        for d in derivees:
            ton = d.get("tonalite", "ut").lower().replace("♭", "b").replace("é", "e")
            if ton not in TONALITES:
                raise SystemExit(T("Tonalité inconnue « %s » (possibles : %s)", "Unknown key \"%s\" (possible: %s)")
                                 % (d.get("tonalite"), ", ".join(TONALITES)))
            diat, chrom = TONALITES[ton]
            octv = int(d.get("octave", 0))
            diat += 7 * octv
            chrom += 12 * octv
            delta = interval_en_quintes(diat, chrom)
            clef = d.get("clef", "G")
            nom_partie = d["nom"]

            # ---- <Part> ----
            np_ = copy.deepcopy(p)
            np_.set("id", str(prochain_part))
            prochain_part += 1
            for st in np_.findall("Staff"):
                for t in ("eid", "linkedTo", "bracket", "barLineSpan", "defaultClef",
                          "defaultConcertClef", "defaultTransposingClef"):
                    for x in st.findall(t):
                        st.remove(x)
                st.append(ET.Element("defaultClef"))
                st.find("defaultClef").text = clef
            for x in np_.findall("show"):
                np_.remove(x)
            show = ET.Element("show")
            show.text = "0"                       # masquée dans le conducteur
            np_.insert(list(np_).index(np_.find("Staff")) + 1, show)
            set_tag(np_, "trackName", nom_partie)
            inst = np_.find("Instrument")
            for t in ("clef", "concertClef", "transposingClef", "transposeDiatonic", "transposeChromatic"):
                for x in inst.findall(t):
                    inst.remove(x)
            set_tag(inst, "longName", nom_partie)
            set_tag(inst, "shortName", d.get("abrege", nom_partie))
            set_tag(inst, "trackName", nom_partie)
            ancre = "instrumentId" if inst.find("instrumentId") is not None else "trackName"
            if chrom:
                set_tag(inst, "transposeChromatic", -chrom, apres=ancre)
                set_tag(inst, "transposeDiatonic", -diat, apres=ancre)
            set_tag(inst, "clef", clef, apres=ancre)
            for ch in inst.findall("Channel"):
                for t in ("midiPort", "midiChannel"):
                    for x in ch.findall(t):
                        ch.remove(x)
            nouvelles_parts.append(np_)

            # ---- <Staff> : copie du contenu musical ----
            ns = copy.deepcopy(source)
            ns.set("id", str(prochain_staff))
            prochain_staff += 1
            nettoyer(ns)
            nb_notes = 0
            for note in ns.iter("Note"):
                for x in note.findall("tpc2"):
                    note.remove(x)
                tpc = note.find("tpc")
                if tpc is not None and delta:
                    t2 = ET.Element("tpc2")
                    t2.text = str(transposer_tpc(int(tpc.text), delta))
                    note.insert(list(note).index(tpc) + 1, t2)
                nb_notes += 1
            for ks in ns.iter("KeySig"):
                for x in ks.findall("actualKey"):
                    ks.remove(x)
                ck = ks.find("concertKey")
                if ck is not None and delta:
                    ak = ET.Element("actualKey")
                    ak.text = str(transposer_armure(int(ck.text), delta))
                    ks.insert(list(ks).index(ck) + 1, ak)
            nouveaux_staffs.append(ns)
            controles.append((ns, chrom, delta))
            journal.append("  + %-28s depuis « %s » (%s, octave %+d, clef %s) – %d notes"
                           % (nom_partie, nom, d.get("tonalite"), octv, clef, nb_notes))

    # insertion : nouvelles <Part> après la dernière <Part>, nouveaux <Staff> à la fin
    pos = list(score).index(parts[-1]) + 1
    for i, np_ in enumerate(nouvelles_parts):
        score.insert(pos + i, np_)
    pos = list(score).index(dernier_staff) + 1
    for i, ns in enumerate(nouveaux_staffs):
        score.insert(pos + i, ns)

    verifier(controles)
    return len(nouvelles_parts)


NOMS_TPC = "FCGDAEB"


def tpc_vers_classe(tpc):
    """tpc (14 = do) -> classe de hauteur 0..11"""
    nat = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    i = tpc + 1                      # -1 = Fbb
    lettre = NOMS_TPC[i % 7]
    alt = i // 7 - 2
    return (nat[lettre] + alt) % 12


def verifier(controles):
    """Contrôle de cohérence : la note écrite (tpc2) correspond bien à hauteur + transposition."""
    for ns, chrom, delta in controles:
        for note in ns.iter("Note"):
            pitch = int(note.findtext("pitch"))
            tpc = int(note.findtext("tpc"))
            ecrit = int(note.findtext("tpc2")) if note.find("tpc2") is not None else tpc
            if tpc_vers_classe(tpc) != pitch % 12 or tpc_vers_classe(ecrit) != (pitch + chrom) % 12:
                raise SystemExit(T("Incohérence de transposition détectée (hauteur %d) – export annulé.",
                                   "Transposition inconsistency detected (pitch %d) – export cancelled.") % pitch)


def fabriquer_copie(chemin_mscz, dossier_tmp, voix_cfg, journal):
    copie = os.path.join(dossier_tmp, "partition_derivee.mscz")
    with zipfile.ZipFile(chemin_mscz) as zin:
        noms = zin.namelist()
        principal = fichier_principal(zin)
        racine = ET.fromstring(zin.read(principal))
        lire_noms_extraits(zin)
        score = racine.find("Score")
        n = creer_parties_derivees(score, voix_cfg, journal)
        donnees = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(racine, encoding="utf-8")
        with zipfile.ZipFile(copie, "w", zipfile.ZIP_DEFLATED) as zout:
            for nom in noms:
                if nom == principal:
                    zout.writestr(nom, donnees)
                else:
                    zout.writestr(zin.getinfo(nom), zin.read(nom))
    return copie, n


# ---------------------------------------------------------------------------
#  Appels à MuseScore
# ---------------------------------------------------------------------------
def lancer(mscore, args, journal, quoi="MuseScore"):
    env = dict(os.environ)
    kw = {}
    if platform.system() == "Linux":
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    if platform.system() == "Windows":
        kw["creationflags"] = 0x08000000      # CREATE_NO_WINDOW
    r = subprocess.run([mscore] + args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    if r.returncode != 0:
        code = r.returncode & 0xFFFFFFFF
        cause = T(" (plantage de MuseScore)", " (MuseScore crashed)") if code >= 0xC0000000 else ""
        journal.append(T("  ! %s : échec, code 0x%08X%s", "  ! %s: failed, code 0x%08X%s") % (quoi, code, cause))
        err = [l for l in r.stderr.decode("utf-8", "replace").strip().splitlines()
               if "ERROR" in l or "error" in l][-3:]
        journal.extend("    " + l[-160:] for l in err)
    return r.returncode == 0


def nom_fichier(s):
    return re.sub(r'[\\/:*?"<>|]+', "_", s).strip()


EXTENSIONS_EXPORT = (".pdf", ".png", ".mid", ".mp3")


def dossier_sortie(chemin, cfg):
    titre = os.path.splitext(os.path.basename(chemin))[0]
    return os.path.join(os.path.dirname(chemin), cfg.get("dossier_sortie", "{titre} - export").format(titre=titre))


def dossier_libre(sortie):
    """« X - export » existe -> « X - export (2) », « (3) »…"""
    n = 2
    while os.path.exists("%s (%d)" % (sortie, n)):
        n += 1
    return "%s (%d)" % (sortie, n)


NOM_PDF_UNIQUE = T("{titre} - conducteur et parties.pdf", "{titre} - score and parts.pdf")
NOM_PDF_CHOIX = T("{titre} - parties choisies.pdf", "{titre} - selected parts.pdf")   # sélection partielle
CONDUCTEUR = T("Conducteur", "Full score")


def cle_nom(n):
    return re.sub(r"\s+", " ", (n or "").replace("♭", "b").strip().lower())


def choisi(cfg, nom):
    """Instrument coché ? (pas de sélection = tout est exporté)"""
    sel = cfg.get("selection")
    return sel is None or cle_nom(nom) in sel


def parties_enregistrees(chemin):
    """Noms des parties enregistrées dans la partition (dossier Excerpts/), liste vide s'il n'y en a pas."""
    noms = []
    with zipfile.ZipFile(chemin) as z:
        try:
            cont = ET.fromstring(z.read("META-INF/container.xml"))
            chemins = [rf.get("full-path") for rf in cont.iter("rootfile")
                       if rf.get("full-path", "").startswith("Excerpts/") and rf.get("full-path").endswith(".mscx")]
        except Exception:
            chemins = []
        if not chemins:
            chemins = sorted(n for n in z.namelist() if n.startswith("Excerpts/") and n.endswith(".mscx"))
        for c in chemins:
            try:
                sc = ET.fromstring(z.read(c)).find("Score")
            except Exception:
                continue
            nom = (sc.findtext("name") or "").strip()
            if not nom:
                for mt in sc.findall("metaTag"):
                    if mt.get("name") == "partName" and (mt.text or "").strip():
                        nom = mt.text.strip()
            if nom:
                noms.append(nom)
    return noms


def noms_parties_partition(chemin):
    """Noms des parties tels que MuseScore les exportera (parties enregistrées, sinon une par instrument)."""
    noms = parties_enregistrees(chemin)
    if not noms:
        with zipfile.ZipFile(chemin) as z:
            score = ET.fromstring(z.read(fichier_principal(z))).find("Score")
        for p in score.findall("Part"):
            if p.findtext("show") != "0":
                noms.append((p.findtext("trackName") or nom_instrument(p)).strip())
    return noms


# réglages de page recopiés du conducteur vers les parties jamais mises en page
STYLE_PAGE = ("pageWidth", "pageHeight", "pagePrintableWidth",
              "pageEvenLeftMargin", "pageOddLeftMargin", "pageEvenTopMargin", "pageEvenBottomMargin",
              "pageOddTopMargin", "pageOddBottomMargin", "pageTwosided", "spatium",
              "minSystemDistance", "maxSystemDistance", "enableVerticalSpread",
              "minSystemSpread", "maxSystemSpread", "maxPageFillSpread")


def style_page_conducteur(chemin):
    """Réglages STYLE_PAGE du conducteur (score_style.mss, sinon <Style> du .mscx)."""
    with zipfile.ZipFile(chemin) as z:
        if "score_style.mss" in z.namelist():
            style = ET.fromstring(z.read("score_style.mss")).find("Style")
        else:
            style = ET.fromstring(z.read(fichier_principal(z))).find("Score/Style")
    if style is None:
        return {}
    return {t: style.find(t) for t in STYLE_PAGE if style.find(t) is not None}


def appliquer_style_page(mscz, reglages):
    """Remplace la mise en page d'une partie extraite (score_style.mss ET <Style> du .mscx)."""
    tmp = mscz + ".tmp"
    with zipfile.ZipFile(mscz) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        principal = fichier_principal(zin)
        for nom in zin.namelist():
            donnees = zin.read(nom)
            if nom in ("score_style.mss", principal):
                racine = ET.fromstring(donnees)
                style = racine.find("Style") if nom.endswith(".mss") else racine.find("Score/Style")
                if style is not None:
                    for t, el in reglages.items():
                        ancien = style.find(t)
                        if ancien is not None:
                            style.remove(ancien)
                        style.append(copy.deepcopy(el))
                    donnees = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(racine, encoding="utf-8")
            zout.writestr(zin.getinfo(nom), donnees)
    os.replace(tmp, mscz)


def vider_export(sortie, titre, formats, selection=None):
    """Écraser = retirer les anciens fichiers de ce morceau, UNIQUEMENT pour les formats cochés
    (évite les parties périmées sans toucher aux autres formats) et, si seuls certains
    instruments sont choisis, UNIQUEMENT pour ces instruments."""
    if not os.path.isdir(sortie):
        return 0
    unique = NOM_PDF_UNIQUE.format(titre=titre) if selection is None else NOM_PDF_CHOIX.format(titre=titre)

    def instrument_du_fichier(f):
        base = re.sub(r"(-\d+)?\.(pdf|png)$", "", f, flags=re.I)
        if base == titre:
            return CONDUCTEUR
        if base.startswith(titre + " - "):
            return base[len(titre) + 3:]
        return None

    def concerne(f):
        if not f.startswith(titre):
            return False
        bas = f.lower()
        if f == unique:
            return "pdfunique" in formats
        if f in (NOM_PDF_UNIQUE.format(titre=titre), NOM_PDF_CHOIX.format(titre=titre)):
            return False
        if selection is not None and bas.endswith((".pdf", ".png")):
            ins = instrument_du_fichier(f)
            if ins is None or cle_nom(ins) not in {cle_nom(nom_fichier(x)) for x in selection}:
                return False
        if bas.endswith(".pdf"):
            return "pdf" in formats
        if bas.endswith(".png"):
            return "png" in formats
        if bas.endswith(".mid"):
            return "mid" in formats and f == titre + ".mid"
        if bas.endswith(".mp3"):
            return "mp3" in formats and f == titre + ".mp3"
        return False

    n = 0
    for f in os.listdir(sortie):
        if concerne(f):
            try:
                os.remove(os.path.join(sortie, f))
                n += 1
            except OSError:
                pass
    return n


def transposer_partie(src_mscz, dst_mscz, d):
    """Fabrique une partie transposée à partir de la PARTIE SOURCE déjà extraite par MuseScore :
    même mise en page (sauts, espacements, format, style), seuls instrument, clef et notes changent."""
    diat, chrom = TONALITES[d["tonalite"]]
    diat += 7 * d.get("octave", 0)
    chrom += 12 * d.get("octave", 0)
    delta = interval_en_quintes(diat, chrom)
    clef = d["clef"]
    with zipfile.ZipFile(src_mscz) as zin:
        principal = fichier_principal(zin)
        racine = ET.fromstring(zin.read(principal))
        score = racine.find("Score")
        parts = score.findall("Part")
        # partie à plusieurs portées : toutes sont transposées ; la clef n'est changée que si
        # toutes les portées ont la même clef (sinon chacune garde la sienne)
        portees_parts = [(p, st) for p in parts for st in p.findall("Staff")]
        plusieurs = len(portees_parts) > 1

        def clef_source(p, st):
            return (st.findtext("defaultClef") or p.findtext("Instrument/clef")
                    or p.findtext("Instrument/concertClef") or "G").strip()
        changer_clef = len({clef_source(p, st) for p, st in portees_parts}) == 1
        # instrument d'origine de chaque partie : sert à reconnaître, dans un changement
        # d'instrument, le RETOUR à l'instrument transposé (même instrument, ou même clef et
        # même transposition)
        signature_source = {}
        for p, st in portees_parts:
            signature_source[id(p)] = (p.findtext("Instrument/instrumentId") or "",
                                       clef_source(p, st),
                                       int(p.findtext("Instrument/transposeChromatic") or 0))
        # liens vers le conducteur : inutiles dans une partie autonome
        for parent in racine.iter():
            for x in parent.findall("linkedTo"):
                parent.remove(x)
        # ---- instrument(s) ----
        delta_source_part = {}
        for part in parts:
            if changer_clef:
                for st in part.findall("Staff"):
                    for t in ("defaultClef", "defaultConcertClef", "defaultTransposingClef"):
                        for x in st.findall(t):
                            st.remove(x)
                    dc = ET.SubElement(st, "defaultClef")
                    dc.text = clef
            inst = part.find("Instrument")
            src_d = int(inst.findtext("transposeDiatonic") or 0)
            src_c = int(inst.findtext("transposeChromatic") or 0)
            delta_source_part[id(part)] = interval_en_quintes(-src_d, -src_c) if src_c else 0
            for t in ("transposeDiatonic", "transposeChromatic"):
                for x in inst.findall(t):
                    inst.remove(x)
            if changer_clef:
                for t in ("clef", "concertClef", "transposingClef"):
                    for x in inst.findall(t):
                        inst.remove(x)
            if not plusieurs:
                # une seule portée : l'instrument prend le nom de la partie transposée
                set_tag(part, "trackName", d["nom"])
                set_tag(inst, "longName", d["nom"])
                set_tag(inst, "shortName", d.get("abrege", d["nom"]))
                set_tag(inst, "trackName", d["nom"])
            ancre = "instrumentId" if inst.find("instrumentId") is not None else "trackName"
            if chrom:
                set_tag(inst, "transposeChromatic", -chrom, apres=ancre)
                set_tag(inst, "transposeDiatonic", -diat, apres=ancre)
            if changer_clef:
                set_tag(inst, "clef", clef, apres=ancre)
        part_de_portee = [p for p, st in portees_parts]
        # ---- titre de la partie ----
        for mt in score.findall("metaTag"):
            if mt.get("name") == "partName":
                mt.text = d["nom"]
        for txt in score.iter("Text"):
            if txt.findtext("style") == "instrument_excerpt" and txt.find("text") is not None:
                txt.find("text").text = d["nom"]
        # ---- musique ----
        controles, messages = [], []
        for i_portee, staff in enumerate(score.findall("Staff")):
            delta_source = delta_source_part.get(id(part_de_portee[i_portee]), 0) \
                if i_portee < len(part_de_portee) else 0
            # transposition « basse » : phrases trop graves une octave au-dessus ;
            # les repères O+ / O- / O ne doivent jamais apparaître dans la partie
            if d.get("basse") is not None:
                hautes, alertes, reperes = choisir_octaves(staff, d["basse"])
                for mes, ch in hautes:
                    for note in ch.findall("Note"):
                        note.find("pitch").text = str(int(note.findtext("pitch")) + 12)
                for el, parent in reperes:
                    parent.remove(el)
                if hautes:
                    messages.append(T("octave haute : ", "upper octave: ") + zones_mesures(m for m, _ in hautes))
                messages.extend("⚠ " + a for a in alertes)
            part_source = part_de_portee[i_portee] if i_portee < len(part_de_portee) else None
            sig = signature_source.get(id(part_source), ("", clef, 0))

            def est_retour(ic):
                ins = ic.find("Instrument")
                if ins is None:
                    return False
                if sig[0] and ins.findtext("instrumentId") == sig[0]:
                    return True
                return ((ins.findtext("clef") or "G").strip() == sig[1]
                        and int(ins.findtext("transposeChromatic") or 0) == sig[2])

            # changements d'instrument : le retour à l'instrument d'origine devient un retour à
            # l'instrument TRANSPOSÉ (nom, transposition, clef) ; un passage confié à un autre
            # instrument (ex. voix) garde le sien. Chaque note est écrite pour l'instrument en jeu.
            etat_principal = (chrom, delta)
            etat_note, mesures_ic, mesures_retour = {}, set(), set()
            etat = etat_principal
            armure_concert, a_inserer = None, []
            for mesure in staff.findall("Measure"):
                fin = etat
                for voix in mesure.findall("voice"):
                    e = etat
                    en_attente = []         # armure posée pour le changement d'instrument qui suit
                    for el in voix:
                        if el.tag == "InstrumentChange":
                            avant = e
                            mesures_ic.add(id(mesure))
                            ins = el.find("Instrument")
                            if est_retour(el):
                                mesures_retour.add(id(mesure))
                                if ins is not None:
                                    for t in ("transposeDiatonic", "transposeChromatic"):
                                        for x in ins.findall(t):
                                            ins.remove(x)
                                    ancre_ic = "instrumentId" if ins.find("instrumentId") is not None else "trackName"
                                    if chrom:
                                        set_tag(ins, "transposeChromatic", -chrom, apres=ancre_ic)
                                        set_tag(ins, "transposeDiatonic", -diat, apres=ancre_ic)
                                    if changer_clef:
                                        for x in ins.findall("clef"):
                                            ins.remove(x)
                                        set_tag(ins, "clef", clef, apres=ancre_ic)
                                    if not plusieurs:
                                        set_tag(ins, "longName", d["nom"])
                                        set_tag(ins, "shortName", d.get("abrege", d["nom"]))
                                        set_tag(ins, "trackName", d["nom"])
                                e = etat_principal
                            else:
                                ic_c = -int(ins.findtext("transposeChromatic") or 0) if ins is not None else 0
                                ic_d = -int(ins.findtext("transposeDiatonic") or 0) if ins is not None else 0
                                e = (ic_c, interval_en_quintes(ic_d, ic_c) if ic_c else 0)
                            fin = e
                            for ks_ic in en_attente:
                                etat_note[id(ks_ic)] = e
                            if not en_attente and e[1] != avant[1] and armure_concert is not None:
                                # la transposition change sans armure prévue : on en ajoute une
                                ks_ic = ET.Element("KeySig")
                                ET.SubElement(ks_ic, "concertKey").text = str(armure_concert)
                                ET.SubElement(ks_ic, "forInstrumentChange").text = "1"
                                etat_note[id(ks_ic)] = e
                                a_inserer.append((voix, el, ks_ic))
                            en_attente = []
                        elif el.tag == "KeySig":
                            etat_note[id(el)] = e
                            if el.findtext("concertKey") is not None:
                                armure_concert = int(el.findtext("concertKey"))
                            if el.findtext("forInstrumentChange") == "1":
                                en_attente.append(el)
                        for n in el.iter("Note"):
                            etat_note[id(n)] = e
                etat = fin
            for voix, ic_el, ks_ic in a_inserer:
                voix.insert(list(voix).index(ic_el), ks_ic)
            premiere = changer_clef
            for mesure in staff.iter("Measure") if changer_clef else ():
                for voix in mesure.findall("voice"):
                    for c in list(voix.findall("Clef")):
                        if premiere and c.findtext("isHeader") == "1":
                            for t in ("concertClefType", "transposingClefType"):
                                set_tag(c, t, clef)
                        elif id(mesure) in mesures_retour:
                            for t in ("concertClefType", "transposingClefType"):
                                set_tag(c, t, clef)     # clef du retour à l'instrument transposé
                        elif id(mesure) in mesures_ic:
                            pass                       # clef d'un autre instrument : gardée
                        else:
                            voix.remove(c)          # changements de clef en cours de morceau
                premiere = False
            # sens des hampes : celui de la partie source (choisi pour SA clef) n'a plus de sens
            # après changement de clef / d'octave -> MuseScore le recalcule (ligne du milieu,
            # même sens pour toute une ligature). On le garde seulement s'il y a plusieurs voix.
            for mesure in staff.iter("Measure"):
                voix_pleines = [v for v in mesure.findall("voice") if v.find("Chord") is not None]
                if len(voix_pleines) > 1:
                    continue
                for v in voix_pleines:
                    for el in v.iter():
                        if el.tag in ("Chord", "Beam"):
                            for sd in el.findall("StemDirection"):
                                el.remove(sd)
            for note in staff.iter("Note"):
                for x in note.findall("tpc2"):
                    note.remove(x)
                c_n, d_n = etat_note.get(id(note), etat_principal)
                tpc = note.find("tpc")
                if tpc is not None and d_n:
                    t2 = ET.Element("tpc2")
                    t2.text = str(transposer_tpc(int(tpc.text), d_n))
                    note.insert(list(note).index(tpc) + 1, t2)
                # contrôle : la note écrite correspond à la hauteur + transposition en jeu
                pitch = int(note.findtext("pitch"))
                if tpc is not None:
                    ecrit = int(note.findtext("tpc2")) if note.find("tpc2") is not None else int(tpc.text)
                    if tpc_vers_classe(int(tpc.text)) != pitch % 12 or tpc_vers_classe(ecrit) != (pitch + c_n) % 12:
                        raise SystemExit(T("Incohérence de transposition détectée (hauteur %d) – export annulé.",
                                           "Transposition inconsistency detected (pitch %d) – export cancelled.") % pitch)
            for ks in staff.iter("KeySig"):
                for x in ks.findall("actualKey"):
                    ks.remove(x)
                c_k, d_k = etat_note.get(id(ks), etat_principal)
                ck = ks.find("concertKey")
                if ck is not None and d_k:
                    ak = ET.Element("actualKey")
                    ak.text = str(transposer_armure(int(ck.text), d_k))
                    ks.insert(list(ks).index(ck) + 1, ak)
            # accords chiffrés : stockés à la hauteur ÉCRITE de la portée -> on les décale aussi
            delta_harm = delta - delta_source
            if delta_harm:
                for h in staff.iter("Harmony"):
                    for info in [h] + h.findall("harmonyInfo"):
                        for t in ("root", "bass"):
                            el = info.find(t)
                            if el is not None and el.text and el.text.strip().lstrip("-").isdigit():
                                el.text = str(transposer_tpc(int(el.text), delta_harm))
        # (contrôle de cohérence fait note par note ci-dessus)
        donnees = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(racine, encoding="utf-8")
        with zipfile.ZipFile(dst_mscz, "w", zipfile.ZIP_DEFLATED) as zout:
            for nom in zin.namelist():
                if nom == principal:
                    zout.writestr(nom, donnees)
                elif not nom.startswith("Thumbnails/"):
                    zout.writestr(zin.getinfo(nom), zin.read(nom))
    return messages


# ---------------------------------------------------------------------------
#  Paroles du MIDI (karaoké) : une seule voix, accents lisibles
# ---------------------------------------------------------------------------
def _vlq(b, i):
    v = 0
    while True:
        c = b[i]
        i += 1
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, i


def _ecrire_vlq(v):
    out = [v & 0x7F]
    v >>= 7
    while v:
        out.insert(0, (v & 0x7F) | 0x80)
        v >>= 7
    return bytes(out)


def _evenements(piste):
    """[(delta, octets de l'événement complet)] — statut courant développé"""
    ev, i, statut = [], 0, None
    while i < len(piste):
        delta, i = _vlq(piste, i)
        debut = i
        c = piste[i]
        if c == 0xFF:
            longueur, j = _vlq(piste, i + 2)
            i = j + longueur
            ev.append((delta, piste[debut:i]))
            continue
        if c in (0xF0, 0xF7):
            longueur, j = _vlq(piste, i + 1)
            i = j + longueur
            ev.append((delta, piste[debut:i]))
            continue
        if c & 0x80:
            statut = c
            i += 1
            donnees_debut = i
        else:
            donnees_debut = i
        n = 1 if statut & 0xF0 in (0xC0, 0xD0) else 2
        i = donnees_debut + n
        ev.append((delta, bytes([statut]) + piste[donnees_debut:i]))
    return ev


def _texte_meta(e):
    """(type, texte) d'un événement méta de texte, sinon None"""
    if len(e) > 2 and e[0] == 0xFF and e[1] in (0x01, 0x03, 0x05):
        longueur, j = _vlq(e, 2)
        return e[1], e[j:j + longueur]
    return None


def _cp1252(txt):
    try:
        t = txt.decode("utf-8").replace("\u266d", "b").replace("\u266f", "#")
        return t.encode("cp1252", "replace")
    except UnicodeDecodeError:
        return txt                  # déjà en Latin-1 / Windows


def paroles_midi(chemin, choix="auto"):
    """MuseScore écrit les paroles de TOUTES les portées dans le MIDI, en UTF-8 : un lecteur
    karaoké (Van Basco…) les mélange et affiche mal les accents. On ne garde que les paroles
    d'une voix (« auto » : la première portée qui en a ; sinon le nom d'un instrument ;
    « toutes » ; « aucune ») et on les réencode pour Windows (cp1252)."""
    with open(chemin, "rb") as f:
        b = f.read()
    if b[:4] != b"MThd":
        return ""
    entete_len = struct.unpack(">I", b[4:8])[0]
    entete = b[:8 + entete_len]
    pistes, pos = [], 8 + entete_len
    while pos + 8 <= len(b):
        typ, longueur = b[pos:pos + 4], struct.unpack(">I", b[pos + 4:pos + 8])[0]
        pistes.append((typ, b[pos + 8:pos + 8 + longueur]))
        pos += 8 + longueur
    infos = []                    # (nom de piste, a des paroles)
    evs = []
    for typ, d in pistes:
        e = _evenements(d) if typ == b"MTrk" else None
        evs.append(e)
        nom, paroles = "", False
        for _, x in e or []:
            t = _texte_meta(x)
            if t and t[0] == 0x03 and not nom:
                nom = _cp1252(t[1]).decode("cp1252", "replace")
            if t and t[0] == 0x05:
                paroles = True
        infos.append((nom, paroles))
    avec = [i for i, (_, p) in enumerate(infos) if p]
    if not avec:
        return ""
    c = (choix or "auto").strip().lower()
    if c in ("toutes", "all"):
        garder = set(avec)
    elif c in ("aucune", "none"):
        garder = set()
    elif c == "auto":
        garder = {avec[0]}
    else:
        garder = {i for i in avec if c in infos[i][0].lower()} or {avec[0]}
    sortie = [entete]
    for i, (typ, d) in enumerate(pistes):
        if evs[i] is None:
            sortie.append(typ + struct.pack(">I", len(d)) + d)
            continue
        # couplets : MuseScore écrit TOUS les couplets à chaque passage d'une reprise ; on ne
        # garde que le couplet du passage (1er passage -> couplet 1, 2e -> couplet 2…)
        retirer = set()
        if i in garder:
            t_abs, groupes, courant = 0, [], None
            for k, (delta, x) in enumerate(evs[i]):
                t_abs += delta
                tm = _texte_meta(x)
                if tm and tm[0] == 0x05:
                    if courant and courant[0] == t_abs:
                        courant[1].append(k)
                    else:
                        courant = (t_abs, [k])
                        groupes.append(courant)
                elif delta:
                    courant = None
            vus = {}
            for _, ks in groupes:
                if len(ks) < 2:
                    continue
                cle = tuple(evs[i][k][1] for k in ks)
                vus[cle] = vus.get(cle, 0) + 1
                choisi_k = ks[min(vus[cle], len(ks)) - 1]
                retirer.update(k for k in ks if k != choisi_k)
        neuf, report = bytearray(), 0
        for k, (delta, x) in enumerate(evs[i]):
            t = _texte_meta(x)
            if t and t[0] == 0x05 and (i not in garder or k in retirer):
                report += delta             # parole retirée : son délai passe à l'événement suivant
                continue
            if t and t[0] in (0x01, 0x03, 0x05):
                txt = _cp1252(t[1])
                x = bytes([0xFF, t[0]]) + _ecrire_vlq(len(txt)) + txt
            neuf += _ecrire_vlq(delta + report) + x
            report = 0
        sortie.append(b"MTrk" + struct.pack(">I", len(neuf)) + bytes(neuf))
    with open(chemin, "wb") as f:
        f.write(b"".join(sortie))
    noms = ", ".join(infos[i][0] or str(i) for i in sorted(garder)) or T("aucune", "none")
    return T("  paroles du MIDI : %s (accents pour Windows)", "  MIDI lyrics: %s (Windows accents)") % noms


# ---------------------------------------------------------------------------
#  Accel. / rall. juste avant un D.S. / D.C. : le tempo atteint est gardé après le renvoi
# ---------------------------------------------------------------------------
def _tempos_midi(chemin):
    """[(tick, bpm)] de la piste de tempo d'un MIDI exporté par MuseScore, et la division"""
    with open(chemin, "rb") as f:
        b = f.read()
    div = struct.unpack(">H", b[12:14])[0]
    pos, res = 8 + struct.unpack(">I", b[4:8])[0], []
    while pos + 8 <= len(b):
        longueur = struct.unpack(">I", b[pos + 4:pos + 8])[0]
        d = b[pos + 8:pos + 8 + longueur]
        pos += 8 + longueur
        t = 0
        for delta, x in _evenements(d):
            t += delta
            if x[:2] == b"\xff\x51":
                res.append((t, 60000000.0 / int.from_bytes(x[3:6], "big")))
        if res:
            break
    return res, div


def tempo_garde_apres_renvoi(mscore, local, tmp, journal):
    """MuseScore applique un tempo à un ENDROIT de la partition : après un D.S. / D.C., la lecture
    reprend au tempo écrit au Segno, même si un accel. (ou un rall.) vient de finir juste avant le
    renvoi. Dans ce cas (variation progressive qui se termine sur la mesure du renvoi), l'audio est
    fait d'une copie dépliée où le passage après le renvoi garde le tempo atteint. La partition, les
    PDF et les parties ne changent pas. Renvoie le fichier à utiliser pour l'audio, ou None."""
    with zipfile.ZipFile(local) as z:
        principal = fichier_principal(z)
        racine = ET.fromstring(z.read(principal))
    score = racine.find("Score")
    st1 = score.find("Staff")
    mesures = [m for m in st1.findall("Measure") if m.find("multiMeasureRest") is None]
    fins_variation = set()
    for i, m in enumerate(mesures):
        for sp in m.iter("Spanner"):
            if sp.get("type") == "GradualTempoChange" and sp.find("next") is not None:
                n = sp.find("next/location/measures")
                fins_variation.add(i + int(n.text) if n is not None and n.text else i)
            if sp.get("type") == "GradualTempoChange" and sp.find("prev") is not None:
                fins_variation.add(i)               # fin du soufflet de tempo (élément « prev »)
    renvois = [i for i, m in enumerate(mesures) if m.find("Jump") is not None or m.find("voice/Jump") is not None]
    if not any(i in fins_variation for i in renvois):
        return None
    # tempos joués (MIDI de la partition telle quelle) : chute de tempo juste après une variation
    mid = os.path.join(tmp, "tempo_controle.mid")
    if not lancer(mscore, ["-o", mid, local], journal, "MIDI (tempo)"):
        return None
    tempos, div = _tempos_midi(mid)
    # fins des variations progressives : suites de changements de tempo rapprochés et réguliers
    rampes, k = [], 0
    while k < len(tempos) - 1:
        j = k
        while j + 1 < len(tempos) and 0 < tempos[j + 1][0] - tempos[j][0] <= 2 * div \
                and abs(tempos[j + 1][1] - tempos[j][1]) < 0.2 * tempos[j][1] and tempos[j + 1][1] != tempos[j][1]:
            j += 1
        if j - k >= 2:
            rampes.append((tempos[j][0], tempos[j][1]))        # (tick du dernier palier, tempo atteint)
        k = j + 1 if j > k else k + 1
    if not rampes:
        return None
    deplie = os.path.join(tmp, "audio_deplie.mscz")
    if not lancer(mscore, ["--unroll-repeats", "-o", deplie, local], journal, T("dépliage des reprises", "unrolling repeats")):
        return None
    with zipfile.ZipFile(deplie) as z:
        principal = fichier_principal(z)
        racine = ET.fromstring(z.read(principal))
        autres = {n: z.read(n) for n in z.namelist() if n != principal}
    score = racine.find("Score")
    st1 = score.find("Staff")
    # tick de début de chaque mesure de la copie dépliée (division 480 comme le MIDI exporté)
    division = int(score.findtext("Division") or 480)
    sig, tick, debuts = (4, 4), 0, []
    for m in st1.findall("Measure"):
        ts = m.find("voice/TimeSig")
        if ts is not None:
            sig = (int(ts.findtext("sigN")), int(ts.findtext("sigD")))
        debuts.append((tick, m))
        if m.get("len"):
            n, dd = m.get("len").split("/")
            tick += int(division * 4 * int(n) / int(dd))
        else:
            tick += int(division * 4 * sig[0] / sig[1])
    facteur = division / float(div)
    poses = 0
    for t, bpm in rampes:
        # la mesure qui suit celle où la variation se termine : c'est le retour du renvoi
        tt = t * facteur
        idx = max((i for i, (tk, _) in enumerate(debuts) if tk <= tt), default=None)
        if idx is None or idx + 1 >= len(debuts):
            continue                                    # variation de la fin du morceau
        cible = debuts[idx + 1][1]
        v = cible.find("voice")
        if v is None:
            continue
        tp = ET.Element("Tempo")
        ET.SubElement(tp, "tempo").text = "%.6f" % (bpm / 60.0)
        ET.SubElement(tp, "visible").text = "0"
        ET.SubElement(tp, "text").text = "%d" % round(bpm)
        premier = next((j for j, e in enumerate(list(v)) if e.tag in ("Chord", "Rest")), len(v))
        v.insert(premier, tp)
        poses += 1
        journal.append(T("  audio : après le renvoi, tempo gardé à %d (fin de l'accel./rall.)",
                         "  audio: after the jump, tempo kept at %d (end of accel./rall.)") % round(bpm))
    if not poses:
        return None
    sortie = os.path.join(tmp, "audio_tempo.mscz")
    with zipfile.ZipFile(sortie, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(principal, b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(racine, encoding="utf-8"))
        for n, dd in autres.items():
            z.writestr(n, dd)
    return sortie


def nb_portees(mscz):
    with zipfile.ZipFile(mscz) as z:
        score = ET.fromstring(z.read(fichier_principal(z))).find("Score")
    return len(score.findall("Staff"))


def noms_conducteur_par_portee(mscz):
    """{eid de portée du conducteur: noms de son instrument} : une partie peut avoir renommé
    son instrument (« Alto »), la propriété peut viser le nom du conducteur (« Melo 2 Eb »)"""
    with zipfile.ZipFile(mscz) as z:
        score = ET.fromstring(z.read(fichier_principal(z))).find("Score")
    res = {}
    for p in score.findall("Part"):
        for st in p.findall("Staff"):
            e = st.findtext("eid")
            if e:
                res[e.strip()] = noms_possibles(p)
    return res


def noms_instrument_partie(mscz, conducteur=None):
    with zipfile.ZipFile(mscz) as z:
        score = ET.fromstring(z.read(fichier_principal(z))).find("Score")
    noms = []
    for p in score.findall("Part"):
        noms += noms_possibles(p)
        for st in p.findall("Staff"):
            lien = (st.findtext("linkedTo") or "").strip()
            if conducteur and lien in conducteur:
                noms += conducteur[lien]
    vus = []
    for n in noms:
        if n.lower() not in vus:
            vus.append(n.lower())
    return vus


def _texte_pdf(t):
    """texte -> chaîne PDF (police standard, codage WinAnsi)"""
    t = t.replace("\u266d", "b").replace("\u266f", "#")
    b = t.encode("cp1252", "replace")
    return b"(" + b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def _largeur(t, taille):
    """largeur approximative d'un texte en Helvetica (points)"""
    etroits, larges = "il.,;:!|'()[] ", "mwMW@"
    l = 0
    for c in t:
        l += 0.28 if c in etroits else 0.83 if c in larges else 0.67 if c.isupper() else 0.556
    return l * taille


def ajouter_sommaire(w, titre, entrees, journal):
    """Pages de sommaire en tête du PDF unique : une ligne cliquable par partie, et des signets.
    entrees : [(nom, page de début (0 = 1re page après le sommaire))]"""
    from pypdf.generic import (DictionaryObject, NameObject, DecodedStreamObject)
    if not w.pages:
        return 0
    box = w.pages[0].mediabox
    larg, haut = float(box.width), float(box.height)
    marge, pas = 56, 22
    par_page = max(5, int((haut - 2 * marge - 90) // pas))
    morceaux = [entrees[i:i + par_page] for i in range(0, len(entrees), par_page)] or [[]]
    nb = len(morceaux)
    polices = DictionaryObject()
    for cle, nom in (("/F1", "/Helvetica"), ("/F2", "/Helvetica-Bold")):
        polices[NameObject(cle)] = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject(nom), NameObject("/Encoding"): NameObject("/WinAnsiEncoding")})
    liens = []
    for k, lot in enumerate(morceaux):
        y = haut - marge
        cs = []
        if k == 0:
            cs.append(b"BT /F2 22 Tf %.1f %.1f Td %s Tj ET" % (marge, y - 22, _texte_pdf(titre)))
            y -= 50
            cs.append(b"BT /F2 14 Tf %.1f %.1f Td %s Tj ET" % (marge, y - 14, _texte_pdf(T("Sommaire", "Contents"))))
            y -= 36
        for nom, page in lot:
            num = str(page + nb + 1)
            cs.append(b"BT /F1 13 Tf %.1f %.1f Td %s Tj ET" % (marge, y - 13, _texte_pdf(nom)))
            cs.append(b"BT /F1 13 Tf %.1f %.1f Td %s Tj ET" % (larg - marge - _largeur(num, 13), y - 13, _texte_pdf(num)))
            # pointillés entre le nom et le numéro
            x0 = marge + _largeur(nom, 13) + 8
            x1 = larg - marge - _largeur(num, 13) - 8
            if x1 > x0:
                cs.append(b"0.6 g BT /F1 13 Tf %.1f %.1f Td %s Tj ET 0 g" % (x0, y - 13, _texte_pdf("." * int((x1 - x0) / 3.6))))
            liens.append((k, (marge - 4, y - 18, larg - marge + 4, y + 2), page))
            y -= pas
        flux = DecodedStreamObject()
        flux.set_data(b"\n".join(cs))
        w.insert_blank_page(width=larg, height=haut, index=k)
        pg = w.pages[k]
        pg[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): polices})
        pg[NameObject("/Contents")] = w._add_object(flux)
    # liens cliquables (selon la version de pypdf) et signets
    try:
        from pypdf.annotations import Link
        for k, rect, page in liens:
            w.add_annotation(page_number=k, annotation=Link(rect=rect, target_page_index=page + nb))
    except Exception:
        journal.append(T("  (sommaire sans liens cliquables : version de pypdf trop ancienne ; les signets restent)",
                         "  (contents without clickable links: pypdf too old; bookmarks are there)"))
    try:
        w.add_outline_item(T("Sommaire", "Contents"), 0)
        for nom, page in entrees:
            w.add_outline_item(nom, page + nb)
    except Exception:
        pass
    return nb


def fusionner_pdf(fichiers, sortie_pdf, journal, noms=None, titre=""):
    """PDF unique conducteur + parties (module pypdf, installé automatiquement si besoin),
    avec un sommaire cliquable en tête si noms est donné."""
    try:
        from pypdf import PdfWriter
    except ImportError:
        kw = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}
        subprocess.run([sys.executable, "-m", "pip", "install", "--user", "-q", "pypdf"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        try:
            import site
            import importlib
            sys.path.append(site.getusersitepackages())
            importlib.invalidate_caches()
            from pypdf import PdfWriter
        except Exception:
            journal.append(T("  ! PDF « conducteur et parties » non créé : module pypdf absent "
                             "(commande : py -m pip install pypdf)",
                             "  ! single PDF not created: pypdf module missing "
                             "(command: py -m pip install pypdf)"))
            return False
    w = PdfWriter()
    entrees = []
    for i, f in enumerate(fichiers):
        if os.path.isfile(f):
            debut = len(w.pages)
            w.append(f)
            if noms and i < len(noms):
                entrees.append((noms[i], debut))
    if noms and entrees and len(entrees) > 1:
        try:
            ajouter_sommaire(w, titre or "", entrees, journal)
        except Exception as e:                       # le PDF reste utilisable sans sommaire
            journal.append(T("  ! sommaire non ajouté : %s", "  ! contents not added: %s") % e)
    cible = sortie_pdf
    for k in range(1, 10):
        try:
            with open(cible, "wb") as out:
                w.write(out)
            break
        except PermissionError:
            # le PDF précédent est sans doute ouvert dans un lecteur (fichier verrouillé) : autre nom
            base, ext = os.path.splitext(sortie_pdf)
            cible = "%s (%d)%s" % (base, k + 1, ext)
    else:
        journal.append(T("  ! PDF unique non enregistré : fichier verrouillé (fermez-le dans le lecteur PDF)",
                         "  ! single PDF not saved: file locked (close it in the PDF viewer)"))
        return False
    if cible != sortie_pdf:
        journal.append(T("  ! « %s » est ouvert dans un lecteur PDF : enregistré sous « %s »",
                         "  ! \"%s\" is open in a PDF viewer: saved as \"%s\"")
                       % (os.path.basename(sortie_pdf), os.path.basename(cible)))
    return cible


def ranger_pages(fichiers_png, cible_sans_ext):
    """x-1.png, x-2.png -> « cible-1.png »… ; une seule page -> « cible.png »."""
    fichiers_png = sorted(fichiers_png, key=lambda f: int(re.search(r"-(\d+)\.png$", f).group(1))
                          if re.search(r"-(\d+)\.png$", f) else 0)
    if len(fichiers_png) == 1:
        shutil.move(fichiers_png[0], cible_sans_ext + ".png")
        return 1
    for f in fichiers_png:
        m = re.search(r"-(\d+)\.png$", f)
        shutil.move(f, "%s-%s.png" % (cible_sans_ext, m.group(1) if m else "1"))
    return len(fichiers_png)


def exporter(chemin, cfg, etape=lambda texte: None, sortie=None):
    t0 = time.time()
    journal = [T("Partition : ", "Score: ") + chemin]
    mscore = trouver_musescore(cfg)
    titre = os.path.splitext(os.path.basename(chemin))[0]
    sortie = sortie or dossier_sortie(chemin, cfg)
    formats = [f.lower() for f in cfg.get("formats", ["pdfunique", "png", "mid", "mp3"])]
    selection = cfg.get("selection")
    if selection is not None:
        journal.append(T("Instruments choisis : ", "Selected instruments: ") + ", ".join(cfg.get("selection_noms", [])))
    if os.path.isdir(sortie) and cfg.get("ecraser", True):
        n = vider_export(sortie, titre, formats, selection)
        if n:
            journal.append(T("Anciens fichiers remplacés (formats cochés seulement) : %d",
                             "Previous files replaced (checked formats only): %d") % n)
    os.makedirs(sortie, exist_ok=True)
    avec_pdf = "pdf" in formats or "pdfunique" in formats
    base = os.path.join(sortie, titre)

    with tempfile.TemporaryDirectory(prefix="mscore_export_") as tmp:
        local = os.path.join(tmp, "conducteur.mscz")      # copie locale : MuseScore ne lit pas sur V:
        shutil.copy2(chemin, local)

        # 1. MIDI / MP3 du conducteur (un appel par format : un plantage n'emporte pas les autres)
        ok = []
        source_audio = local
        if any(f in ("mid", "mp3") for f in formats):
            try:
                source_audio = tempo_garde_apres_renvoi(mscore, local, tmp, journal) or local
            except Exception as e:
                journal.append(T("  ! tempo après le renvoi : %s", "  ! tempo after the jump: %s") % e)
                source_audio = local
        for fmt in [f for f in formats if f in ("mid", "mp3")]:
            etape(T("Conducteur : export %s", "Full score: %s export") % fmt.upper())
            cible = os.path.join(tmp, "out_" + fmt)
            os.makedirs(cible, exist_ok=True)
            if lancer(mscore, ["-o", os.path.join(cible, "x." + fmt), source_audio], journal, "export " + fmt.upper()):
                produits = os.listdir(cible)
                for nomf in produits:
                    shutil.move(os.path.join(cible, nomf), base + nomf[1:])
                if produits:
                    ok.append(fmt.upper())
                else:
                    journal.append(T("  ! export %s : aucun fichier produit", "  ! %s export: no file produced") % fmt.upper())
        if ok:
            journal.append(T("Conducteur : ", "Full score: ") + ", ".join(ok))
        if "MID" in ok and os.path.isfile(base + ".mid"):
            try:
                msg = paroles_midi(base + ".mid", cfg.get("paroles_midi", "auto"))
                if msg:
                    journal.append(msg)
            except Exception as e:
                journal.append(T("  ! paroles du MIDI : %s", "  ! MIDI lyrics: %s") % e)

        if not avec_pdf and "png" not in formats:
            journal.append(T("Terminé en %.0f s → %s", "Done in %.0f s → %s") % (time.time() - t0, sortie))
            return sortie, journal

        # 2. Extraction de toutes les parties, chacune avec SA mise en page
        etape(T("Extraction des parties", "Extracting parts"))
        parts_json = os.path.join(tmp, "parties.json")
        parties = []        # (nom, fichier mscz, dérivée ?)
        if lancer(mscore, [local, "--score-parts", "-o", parts_json], journal, T("extraction des parties", "part extraction")) \
                and os.path.isfile(parts_json):
            with open(parts_json, encoding="utf-8") as f:
                data = json.load(f)
            for i, (nom, b64) in enumerate(zip(data.get("parts", []), data.get("partsBin", []))):
                fp = os.path.join(tmp, "partie_%02d.mscz" % i)
                with open(fp, "wb") as f:
                    f.write(base64.b64decode(b64))
                parties.append((nom, fp, False))

        # 2b. Parties jamais mises en page (non enregistrées dans la partition) : MuseScore leur
        #     donne son style par défaut (marges de 15 mm…) -> on reprend celui du conducteur
        if cfg.get("mise_en_page_conducteur", True) and parties:
            enregistrees = {cle_nom(x) for x in parties_enregistrees(local)}
            a_regler = [(nom, fp) for nom, fp, _ in parties if cle_nom(nom) not in enregistrees]
            reglages = style_page_conducteur(local) if a_regler else {}
            if reglages:
                for nom, fp in a_regler:
                    try:
                        appliquer_style_page(fp, reglages)
                    except Exception as e:
                        journal.append(T("  ! mise en page de « %s » : %s", "  ! layout of \"%s\": %s") % (nom, e))
                journal.append(T("Mise en page du conducteur appliquée aux parties non enregistrées : ",
                                 "Full score layout applied to unsaved parts: ")
                               + ", ".join(nom for nom, _ in a_regler))

        # 3. Parties transposées, fabriquées depuis la partie source (même mise en page)
        etape(T("Fabrication des parties transposées", "Building transposed parts"))
        journal.append(T("Parties transposées (d'après %s) :", "Transposed parts (from %s):") % cfg.get("source_voix", "?"))
        voix = {k.strip().lower(): v for k, v in cfg.get("voix", {}).items()}
        resultat, n, deja = [], 0, set()
        # une propriété désigne d'abord la partie qui porte ce nom ; le nom d'instrument ne sert
        # qu'à défaut, et seulement pour une partie à une portée (une partie « Trombone » qui
        # contient aussi l'euphonium ne doit pas prendre la place de la partie « Eupho Ut »)
        noms_parties = {nom.lower() for nom, _, _ in parties}
        try:
            conducteur_noms = noms_conducteur_par_portee(local)
        except Exception:
            conducteur_noms = {}
        for nom, fp, _ in parties:
            if choisi(cfg, nom):
                resultat.append((nom, fp, False))
            specs = None
            cles = [nom.lower()]
            if nb_portees(fp) == 1:
                cles += [c for c in noms_instrument_partie(fp, conducteur_noms) if c not in noms_parties]
            for cle in cles:
                if cle in voix and cle not in deja:
                    # une partie peut porter plusieurs propriétés : celle de son nom (« Alto ») et
                    # celle du nom de son instrument (« Melo 2 Eb ») -> toutes sont appliquées
                    specs = (specs or []) + voix[cle]
                    deja.add(cle)
            for d in specs or []:
                if not choisi(cfg, d["nom"]):
                    continue
                dst = os.path.join(tmp, "derivee_%02d.mscz" % n)
                n += 1
                try:
                    messages = transposer_partie(fp, dst, d)
                    resultat.append((d["nom"], dst, True))
                    journal.append(T("  + %-34s ← %s (même mise en page)", "  + %-34s ← %s (same layout)") % (d["nom"], nom))
                    journal.extend("      " + m for m in messages)
                except SystemExit as e:
                    journal.append("  ! %s : %s" % (d["nom"], e))
        parties = resultat
        if n == 0 and selection is None:
            journal.append(T("  aucune (pas de propriété « <instrument> » dans cette partition,\n"
                             "  ou nom d'instrument différent de celui de la partition)",
                             "  none (no \"<instrument>\" property in this score,\n"
                             "  or instrument name different from the score)"))
        elif n == 0:
            journal.append(T("  aucune parmi les instruments choisis", "  none among the selected instruments"))

        # 4. PDF et PNG du conducteur et de toutes les parties : un seul appel à MuseScore
        exts = [x for x in ("pdf", "png") if (avec_pdf if x == "pdf" else x in formats)]
        quoi = " + ".join(x.upper() for x in exts)
        etape(T("%s de %s%d partie(s)", "%s of %s%d part(s)")
              % (quoi, T("conducteur et ", "full score and ") if choisi(cfg, CONDUCTEUR) else "", len(parties)))
        dout = os.path.join(tmp, "out")
        os.makedirs(dout, exist_ok=True)
        avec_conducteur = choisi(cfg, CONDUCTEUR)
        sources = ([("conducteur", local)] if avec_conducteur else []) + \
                  [("p%02d" % i, fp) for i, (_, fp, _) in enumerate(parties)]
        if not sources:
            journal.append(T("Aucun instrument choisi pour les PDF / PNG", "No instrument selected for PDF / PNG"))
            journal.append(T("Terminé en %.0f s → %s", "Done in %.0f s → %s") % (time.time() - t0, sortie))
            return sortie, journal
        job = [{"in": src, "out": [os.path.join(dout, cle + "." + x) for x in exts]}
               for cle, src in sources]
        fjob = os.path.join(tmp, "job.json")
        with open(fjob, "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False)
        # résolution des PNG imposée (sinon celle des préférences de MuseScore, souvent 1200 dpi)
        opts_png = ["-r", str(int(cfg.get("png_dpi", 150)))] if "png" in exts else []
        lancer(mscore, opts_png + ["-j", fjob], journal, "export " + quoi)

        cibles = {"conducteur": base}
        for i, (nom, _, _) in enumerate(parties):
            cibles["p%02d" % i] = "%s - %s" % (base, nom_fichier(nom))
        nb_pdf, nb_png, pdfs_ordre, manquants = 0, 0, [], []
        noms_pdf = []
        for cle, _ in sources:
            if avec_pdf:
                f = os.path.join(dout, cle + ".pdf")
                if os.path.isfile(f):
                    if "pdf" in formats:            # PDF séparés demandés : on les range
                        shutil.move(f, cibles[cle] + ".pdf")
                        f = cibles[cle] + ".pdf"
                    pdfs_ordre.append(f)
                    noms_pdf.append(T("Conducteur", "Full score") if cle == "conducteur"
                                    else parties[int(cle[1:])][0])
                    nb_pdf += 1
                else:
                    manquants.append(os.path.basename(cibles[cle]))
            if "png" in formats:
                pages = [os.path.join(dout, x) for x in os.listdir(dout)
                         if re.fullmatch(re.escape(cle) + r"(-\d+)?\.png", x)]
                if pages:
                    nb_png += ranger_pages(pages, cibles[cle])
                else:
                    manquants.append(os.path.basename(cibles[cle]) + " (PNG)")
        nb_p = nb_pdf - (1 if avec_conducteur and nb_pdf else 0)
        quoi_pdf = (T("conducteur + %d parties", "full score + %d parts") if avec_conducteur
                    else T("%d parties", "%d parts")) % max(0, nb_p)
        if "pdfunique" in formats and pdfs_ordre:
            modele = NOM_PDF_UNIQUE if selection is None else NOM_PDF_CHOIX
            unique = os.path.join(sortie, modele.format(titre=titre))
            fait = fusionner_pdf(pdfs_ordre, unique, journal,
                                 noms_pdf if cfg.get("sommaire_pdf", True) else None, titre)
            if fait:
                journal.append(T("PDF unique : %s → %s", "Single PDF: %s → %s") % (quoi_pdf, os.path.basename(fait)))
        if "pdf" in formats:
            journal.append(T("PDF séparés : ", "Separate PDFs: ") + quoi_pdf)
        if "png" in formats:
            journal.append(T("PNG : %d image(s)", "PNG: %d image(s)") % nb_png)
        for m in manquants:
            journal.append(T("  ! non produit : ", "  ! not produced: ") + m)

    journal.append(T("Terminé en %.0f s → %s", "Done in %.0f s → %s") % (time.time() - t0, sortie))
    return sortie, journal


NOTES_FR = {"C": "do", "D": "ré", "E": "mi", "F": "fa", "G": "sol", "A": "la", "B": "si"}
ALT_FR = {-2: "bb", -1: "b", 0: "", 1: "#", 2: "x"}
# zone lisible (hauteur écrite MIDI) par clé : environ 4-5 lignes supplémentaires max
NOMS_CLES_COURTS = {"G": "sol", "F": "fa"}
ZONE_LISIBLE = {"G": (53, 88), "F": (33, 67), "C3": (43, 78), "C4": (40, 74), "C1": (50, 84)}


def nom_note(pitch, tpc):
    i = tpc + 1
    lettre = "FCGDAEB"[i % 7]
    alt = i // 7 - 2
    if LANGUE != "fr":                            # notation anglaise : C4 = do central
        return "%s%s%d" % (lettre, ALT_FR.get(alt, "?"), (pitch - alt) // 12 - 1)
    octave_fr = (pitch - alt) // 12 - 2          # convention française : do3 = do central
    return "%s%s%d" % (NOTES_FR[lettre], ALT_FR.get(alt, "?"), octave_fr)


def tessiture(score, part, d):
    """Tessiture écrite (min, max) de la partie dérivée, + alerte éventuelle."""
    num = 1
    for p in score.findall("Part"):
        if p is part:
            break
        num += len(p.findall("Staff"))
    staff = [s for s in score.findall("Staff") if s.get("id") == str(num)]
    montees = set()
    if staff and d.get("basse") is not None:          # transposition « basse » : passages montés
        haut_conducteur = score.find("Staff")          # repères de section : sur la portée du haut
        hautes, alertes, _ = choisir_octaves(staff[0], d["basse"], debuts_sections(haut_conducteur))
        montees = {id(n) for _, ch in hautes for n in ch.findall("Note")}
        d["zones_hautes"] = zones_mesures(m for m, _ in hautes)
        ALERTES_TESSITURE.extend("« %s » : %s" % (d["nom"], a) for a in alertes)
    notes = [(int(n.findtext("pitch")) + (12 if id(n) in montees else 0), int(n.findtext("tpc")))
             for n in staff[0].iter("Note")] if staff else []
    if not notes:
        return "", None
    diat, chrom = TONALITES[d["tonalite"]]
    diat += 7 * d.get("octave", 0)
    chrom += 12 * d.get("octave", 0)
    alertes_instrument(staff[0], d, chrom, montees)
    delta = interval_en_quintes(diat, chrom)
    bas, haut = min(notes), max(notes)
    # position VUE sur la portée : hauteur écrite + décalage de la clé à octave éventuelle
    vu, cle_base = DECALAGE_CLE.get(d["clef"], (0, d["clef"]))
    texte = "%s → %s" % (nom_note(bas[0] + chrom + vu, transposer_tpc(bas[1], delta)),
                         nom_note(haut[0] + chrom + vu, transposer_tpc(haut[1], delta)))
    lo, hi = ZONE_LISIBLE.get(cle_base, (0, 127))
    alerte = None
    if haut[0] + chrom + vu > hi:
        alerte = T("« %s » : écrit très aigu pour la %s (%s) — octave trop haute ?",
                   "\"%s\": written very high for the %s (%s) — octave too high?") % (
            d["nom"], NOMS_CLES.get(d["clef"], d["clef"]), texte)
    elif bas[0] + chrom + vu < lo:
        alerte = T("« %s » : écrit très grave pour la %s (%s) — octave trop basse ?",
                   "\"%s\": written very low for the %s (%s) — octave too low?") % (
            d["nom"], NOMS_CLES.get(d["clef"], d["clef"]), texte)
    return texte, alerte


ALERTES_TESSITURE = []


def alertes_instrument(staff, d, chrom, montees):
    """Alertes de tessiture propres à l'instrument :
    - note la plus grave « basse » invraisemblable (souvent une confusion de notation : sib0 = Bb1) ;
    - saxophone : notes écrites sous le sib grave, que la partie soit en « basse » ou non."""
    nom = d["nom"]
    lim = d.get("basse")
    if lim is not None and lim < PLANCHER_VENTS:
        ALERTES_TESSITURE.append(T(
            "« %s » : note la plus grave « %s » réel, plus grave que tout instrument à vent — "
            "confusion d'octave ? En notation française do3 = do central (sib0) ; avec une lettre, "
            "la même note s'écrit une octave plus haut (Bb1).",
            "\"%s\": lowest note %s concert, lower than any wind instrument — octave mix-up? "
            "With a letter, C4 = middle C (Bb1); in French notation the same note is sib0.") % (nom, nom_hauteur(lim)))
    def mesures_sous(plancher):
        voix, _ = parcourir_portee(staff)
        return sorted({pos[2] for evts in voix.values() for pos, ch in evts if ch is not None
                       for n in ch.findall("Note")
                       if int(n.findtext("pitch")) + (12 if id(n) in montees else 0) < plancher})

    if est_basse(d) and lim is not None:
        ALERTES_TESSITURE.append(T(
            "« %s » : « Remonter les graves » (mot « basse ») est coché. Il sert à un instrument qui descend moins bas "
            "que la voix d'origine (voix de tuba jouée au sax baryton) ; pour une basse, décochez-le, sinon les "
            "passages graves montent d'une octave.",
            "\"%s\": \"Raise low notes\" (word \"basse\") is ticked. It is meant for an instrument that does not go as low "
            "as the source part (tuba part played on baritone sax); for a bass, untick it, otherwise the low passages "
            "go up an octave.") % nom)
        return
    if est_basse(d):
        cle_base = DECALAGE_CLE.get(d["clef"], (0, d["clef"]))[1]
        ecart = ECRITURE_BASSE.get((d["tonalite"], cle_base))
        if ecart is not None:
            mesures = mesures_sous(MI_GRAVE_BASSE + ecart - chrom)   # note de la portée d'origine
            if mesures:
                ton = {"sib": T("en Sib", "in Bb"), "ut": T("en Ut", "in C")}[d["tonalite"]]
                oct_ = d.get("octave", 0) + 1
                ALERTES_TESSITURE.append(T(
                    "« %s » : notes écrites sous le %s, la note la plus grave d'une basse %s (mi grave réel) (%s) — "
                    "octave trop basse ? Essayer « %s ».",
                    "\"%s\": written notes below %s, the lowest note of a bass %s (concert low E) (%s) — "
                    "octave too low? Try \"%s\".") % (
                    nom, nom_hauteur(MI_GRAVE_BASSE + ecart), ton, zones_mesures(mesures),
                    "%s %s %+d" % (d["tonalite"].capitalize(), NOMS_CLES_COURTS.get(cle_base, cle_base), oct_)))
        return
    if not est_saxophone(d):
        return
    plancher = SIB_GRAVE_SAX - chrom                 # note réelle la plus grave de ce saxophone
    mesures = mesures_sous(plancher)
    if not mesures:
        return
    zones = zones_mesures(mesures)
    if lim is None:
        ALERTES_TESSITURE.append(T(
            "« %s » : notes sous le sib grave du saxophone (%s) — cocher « basse » (note la plus grave : %s) "
            "pour monter ces passages d'une octave.",
            "\"%s\": notes below the saxophone's low Bb (%s) — tick \"basse\" (lowest note: %s) "
            "to raise these passages an octave.") % (nom, zones, nom_hauteur(plancher)))
    else:
        ALERTES_TESSITURE.append(T(
            "« %s » : notes encore sous le sib grave du saxophone (%s) — la note la plus grave « %s » est trop basse, "
            "mettre « basse %s ».",
            "\"%s\": notes still below the saxophone's low Bb (%s) — lowest note %s is too low, "
            "use \"basse %s\".") % (nom, zones, nom_hauteur(lim), nom_hauteur(plancher)))


def plan_export(chemin, cfg):
    """Ce qui va être fait, pour la fenêtre de confirmation."""
    with zipfile.ZipFile(chemin) as z:
        score = ET.fromstring(z.read(fichier_principal(z))).find("Score")
    voix = {k.strip().lower(): (k, v) for k, v in cfg.get("voix", {}).items()}
    utilisees = set()
    lignes = []
    for p in score.findall("Part"):
        nom = nom_instrument(p)
        trouve = None
        for cle in noms_possibles(p):
            if cle.lower() in voix:
                trouve = cle.lower()
                break
        if p.findtext("show") == "0":
            nom += T("  (masqué)", "  (hidden)")
        if trouve:
            utilisees.add(trouve)
            for d in voix[trouve][1]:
                d = dict(d)
                d["tessiture"], alerte = tessiture(score, p, d)
                if alerte:
                    ALERTES_TESSITURE.append(alerte)
                lignes.append((nom, d))
        else:
            lignes.append((nom, None))
    orphelines = [voix[k][0] for k in voix if k not in utilisees]
    return lignes, orphelines


def noter_orphelines(titre, orphelines):
    """Propriétés qui ne correspondent plus à aucun instrument (après un renommage) : notées dans
    parties_config.json pour que l'éditeur « Parties transposées » propose de les supprimer."""
    try:
        with open(FICHIER_CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
        o = dict(cfg.get("proprietes_orphelines", {}))
        if orphelines:
            o[titre] = sorted(set(orphelines))
        else:
            o.pop(titre, None)
        if o == cfg.get("proprietes_orphelines", {}):
            return
        cfg["proprietes_orphelines"] = o
        with open(FICHIER_CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def decrire(d):
    t = TON_EN[d["tonalite"]]
    txt = "%s, %s" % (t, NOMS_CLES.get(d["clef"], d["clef"]))
    if d.get("octave"):
        txt += ", %+d octave" % d["octave"]          # identique dans les deux langues
    if d.get("basse") is not None:
        txt += T(", basse ≥ %s réel", ", bass ≥ %s concert") % nom_hauteur(d["basse"])
    return txt


def nb_etapes(cfg):
    formats = [f.lower() for f in cfg.get("formats", [])]
    n = len([f for f in formats if f in ("mid", "mp3")])
    if "pdf" in formats or "pdfunique" in formats or "png" in formats:
        n += 3
    return n


def memoriser_formats(formats):
    """Garde les formats cochés pour la prochaine fois (dans parties_config.json)."""
    try:
        with open(FICHIER_CONFIG, encoding="utf-8") as f:
            c = json.load(f)
        if c.get("formats") != formats or c.get("formats_v") != 2:
            c["formats"] = formats
            c["formats_v"] = 2
            with open(FICHIER_CONFIG, "w", encoding="utf-8") as f:
                json.dump(c, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def ouvrir_dossier(sortie):
    if platform.system() == "Windows":
        os.startfile(sortie)
    elif platform.system() == "Darwin":
        subprocess.run(["open", sortie])
    else:                                       # Linux (suggestion de graffesmusic)
        subprocess.run(["xdg-open", sortie])


def fenetre(chemin, cfg):
    """Fenêtre unique : confirmation, puis progression animée, puis résultat.
    Renvoie False si tkinter est indisponible (le script passe alors en mode simple)."""
    try:
        import tkinter as tk
        from tkinter import ttk
    except Exception:
        return False
    import threading
    import queue

    lignes, orphelines = plan_export(chemin, cfg)
    titre = os.path.splitext(os.path.basename(chemin))[0]
    noter_orphelines(titre, orphelines)
    sortie = os.path.join(os.path.dirname(chemin), cfg.get("dossier_sortie", "{titre} - export").format(titre=titre))
    nb = sum(1 for _, d in lignes if d)

    w = tk.Tk()
    w.title("Export global — " + titre)
    w.attributes("-topmost", True)
    w.minsize(920, 420)
    racine = ttk.Frame(w, padding=14)
    racine.pack(fill="both", expand=True)
    ttk.Label(racine, text=titre, font=("Segoe UI", 13, "bold")).pack(anchor="w")
    ttk.Label(racine, text=chemin, foreground="#666").pack(anchor="w", pady=(0, 10))
    corps = ttk.Frame(racine)
    corps.pack(fill="both", expand=True)
    boutons = ttk.Frame(racine)
    boutons.pack(anchor="e", pady=(10, 0))

    def vider():
        for x in list(corps.winfo_children()) + list(boutons.winfo_children()):
            x.destroy()

    # instruments proposés : conducteur, parties de la partition, parties transposées
    instruments = [CONDUCTEUR]
    try:
        originaux = noms_parties_partition(chemin)
    except Exception:
        originaux = []
    derivees = [d["nom"] for _, d in lignes if d]
    for n in originaux + derivees:
        if cle_nom(n) not in {cle_nom(x) for x in instruments}:
            instruments.append(n)
    choix_instr = {n: tk.BooleanVar(value=True) for n in instruments}
    resume_instr = tk.StringVar()

    def maj_resume():
        coches = [n for n in instruments if choix_instr[n].get()]
        if len(coches) == len(instruments):
            resume_instr.set(T("Tous les instruments (%d)", "All instruments (%d)") % len(instruments))
        elif not coches:
            resume_instr.set(T("Aucun instrument", "No instrument"))
        else:
            txt = ", ".join(coches)
            if len(txt) > 90:
                txt = txt[:87] + "…"
            resume_instr.set(T("%d sur %d : %s", "%d of %d: %s") % (len(coches), len(instruments), txt))
        maj_bouton()

    def fenetre_instruments():
        top = tk.Toplevel(w)
        top.title(T("Instruments à exporter", "Instruments to export"))
        top.transient(w)
        top.attributes("-topmost", True)
        top.resizable(False, True)
        cadre_h = ttk.Frame(top, padding=(14, 12, 14, 4))
        cadre_h.pack(fill="x")
        tous = tk.BooleanVar(value=all(v.get() for v in choix_instr.values()))

        def basculer_tous():
            for v in choix_instr.values():
                v.set(tous.get())
            maj_resume()

        def maj_tous():
            tous.set(all(v.get() for v in choix_instr.values()))
            maj_resume()

        ttk.Checkbutton(cadre_h, text=T("Tous les instruments", "All instruments"), variable=tous,
                        command=basculer_tous).pack(anchor="w")
        ttk.Separator(top).pack(fill="x", padx=14, pady=4)
        # liste défilante
        zone = ttk.Frame(top, padding=(14, 0, 4, 0))
        zone.pack(fill="both", expand=True)
        toile = tk.Canvas(zone, highlightthickness=0, width=380,
                          height=min(460, 26 * (len(instruments) + 3)))
        barre_d = ttk.Scrollbar(zone, orient="vertical", command=toile.yview)
        liste = ttk.Frame(toile)
        liste.bind("<Configure>", lambda e: toile.configure(scrollregion=toile.bbox("all")))
        toile.create_window((0, 0), window=liste, anchor="nw")
        toile.configure(yscrollcommand=barre_d.set)
        toile.pack(side="left", fill="both", expand=True)
        if 26 * (len(instruments) + 3) > 460:
            barre_d.pack(side="right", fill="y")
            toile.bind_all("<MouseWheel>", lambda e: toile.yview_scroll(int(-e.delta / 120), "units"))

        def groupe(titre_g, noms):
            if not noms:
                return
            ttk.Label(liste, text=titre_g, foreground="#666").pack(anchor="w", pady=(6, 0))
            for n in noms:
                ttk.Checkbutton(liste, text=n, variable=choix_instr[n], command=maj_tous).pack(anchor="w", padx=(12, 0))

        groupe(T("Conducteur", "Full score"), [CONDUCTEUR])
        groupe(T("Parties", "Parts"), [n for n in instruments[1:] if n not in derivees])
        groupe(T("Parties transposées", "Transposed parts"), [n for n in instruments[1:] if n in derivees])

        bas = ttk.Frame(top, padding=(14, 8, 14, 12))
        bas.pack(fill="x")

        def fermer():
            toile.unbind_all("<MouseWheel>")
            top.destroy()

        ttk.Button(bas, text="OK", command=fermer).pack(side="right")
        top.bind("<Return>", lambda *_: fermer())
        top.bind("<Escape>", lambda *_: fermer())
        top.protocol("WM_DELETE_WINDOW", fermer)
        top.update_idletasks()                      # centrée sur la fenêtre principale
        x = w.winfo_rootx() + max(0, (w.winfo_width() - top.winfo_reqwidth()) // 2)
        y = w.winfo_rooty() + max(0, (w.winfo_height() - top.winfo_reqheight()) // 3)
        top.geometry("+%d+%d" % (x, y))
        top.grab_set()
        top.focus_force()

    cible = {}
    choix_formats = {}
    choix_dossier = tk.StringVar(value="ecraser" if cfg.get("ecraser", True) else "nouveau")
    etat_bouton = {}

    def maj_bouton():
        if "b" in etat_bouton:
            formats = [c for c, v in choix_formats.items() if v.get()]
            un_instr = any(v.get() for v in choix_instr.values())
            ok = bool(formats) and (un_instr or any(f in ("mid", "mp3") for f in formats))
            etat_bouton["b"].state(["!disabled"] if ok else ["disabled"])

    # ---------------- 1. confirmation ----------------
    def page_confirmation():
        ttk.Label(corps, text=T("Parties transposées (d'après %s)", "Transposed parts (from %s)") % cfg.get("source_voix", "?"),
                  font=("Segoe UI", 10, "bold")).pack(anchor="w")
        arbre = ttk.Treeview(corps, columns=("partie", "regle", "tess"), show="tree headings",
                             height=min(20, len({n for n, _ in lignes}) + nb))
        for col, txt, larg in (("#0", T("Instrument de la partition", "Score instrument"), 200),
                               ("partie", T("Partie générée", "Generated part"), 300),
                               ("regle", T("Transposition", "Transposition"), 240),
                               ("tess", T("Tessiture lue", "Written range"), 150)):
            arbre.heading(col, text=txt)
            arbre.column(col, width=larg)
        noeuds = {}
        for nom, d in lignes:
            if nom not in noeuds:
                noeuds[nom] = arbre.insert("", "end", text=nom, open=True,
                                           values=("" if d else T("— (partie normale uniquement)", "— (normal part only)"), "", ""))
            if d:
                arbre.insert(noeuds[nom], "end", text="", values=(d["nom"], decrire(d), d.get("tessiture", "")))
        arbre.pack(fill="both", expand=True, pady=(2, 8))
        for _, d in lignes:
            if d and d.get("basse") is not None:
                ttk.Label(corps, text=T("« %s » : octave haute %s  (repères O+ / O- / O pour corriger)",
                                        "\"%s\": upper octave %s  (use O+ / O- / O markers to adjust)")
                          % (d["nom"], d.get("zones_hautes") or T("nulle part", "nowhere")),
                          foreground="#1d4ed8", wraplength=880, justify="left").pack(anchor="w")

        alertes = list(ERREURS_PROPRIETES) + list(ALERTES_TESSITURE)
        for o in orphelines:
            alertes.append(T("Propriété « %s » : aucun instrument de ce nom dans la partition.",
                             "Property \"%s\": no instrument with this name in the score.") % o)
        if nb == 0 and not alertes:
            alertes.append(T("Aucune partie transposée : ajoutez des propriétés « <instrument> » "
                             "(Fichier > Propriétés de la partition).",
                             "No transposed part: add \"<instrument>\" properties "
                             "(File > Score properties)."))
        for a in alertes:
            ttk.Label(corps, text="⚠ " + a, foreground="#b45309", wraplength=880, justify="left").pack(anchor="w")
        ttk.Label(corps, text=T("Tessiture lue = position des notes sur la portée, notation française (do3 = do central).",
                                "Written range = where the notes sit on the staff (C4 = middle C)."),
                  foreground="#666").pack(anchor="w", pady=(6, 0))
        # --- formats ---
        cadre = ttk.LabelFrame(corps, text=T(" Formats à exporter ", " Formats to export "), padding=(10, 4))
        cadre.pack(fill="x", pady=(10, 0))
        actuels = [x.lower() for x in cfg.get("formats", ["pdfunique", "png", "mid", "mp3"])]
        for code, texte in (("pdfunique", T("PDF unique (conducteur + parties)", "Single PDF (score + parts)")),
                            ("pdf", T("PDF séparés", "Separate PDFs")),
                            ("png", "PNG"), ("mid", "MIDI"), ("mp3", T("Audio MP3", "MP3 audio"))):
            v = tk.BooleanVar(value=code in actuels)
            choix_formats[code] = v
            ttk.Checkbutton(cadre, text=texte, variable=v, command=maj_bouton).pack(side="left", padx=(0, 18))

        # --- instruments ---
        cadre_i = ttk.LabelFrame(corps, text=T(" Instruments à exporter ", " Instruments to export "), padding=(10, 4))
        cadre_i.pack(fill="x", pady=(8, 0))
        ttk.Button(cadre_i, text="Instruments…", command=fenetre_instruments).pack(side="left")
        ttk.Label(cadre_i, textvariable=resume_instr, foreground="#444").pack(side="left", padx=(12, 0))
        maj_resume()

        # --- dossier ---
        cadre2 = ttk.LabelFrame(corps, text=T(" Dossier d'export ", " Export folder "), padding=(10, 4))
        cadre2.pack(fill="x", pady=(8, 0))
        if os.path.isdir(sortie):
            ttk.Label(cadre2, text=T("« %s » existe déjà :", "\"%s\" already exists:") % os.path.basename(sortie)).pack(anchor="w")
            ttk.Radiobutton(cadre2, text=T("Écraser l'export précédent (seuls les formats cochés sont remplacés)",
                                           "Overwrite the previous export (only the checked formats are replaced)"),
                            variable=choix_dossier, value="ecraser").pack(anchor="w")
            ttk.Radiobutton(cadre2, text=T("Garder l'ancien et créer « %s »", "Keep it and create \"%s\"")
                            % os.path.basename(dossier_libre(sortie)),
                            variable=choix_dossier, value="nouveau").pack(anchor="w")
        else:
            ttk.Label(cadre2, text=sortie, foreground="#444").pack(anchor="w")

        ttk.Button(boutons, text=T("Annuler", "Cancel"), command=w.destroy).pack(side="right")
        b = ttk.Button(boutons, text=T("Exporter", "Export"), command=page_progression)
        etat_bouton["b"] = b
        b.pack(side="right", padx=(0, 8))
        b.focus_set()
        w.bind("<Return>", lambda *_: page_progression())
        w.bind("<Escape>", lambda *_: w.destroy())

    # ---------------- 2. progression ----------------
    def page_progression():
        if choix_formats:
            formats = [c for c, v in choix_formats.items() if v.get()]
            if not formats:
                return
            cfg["formats"] = formats
            memoriser_formats(formats)
        coches = [n for n in instruments if choix_instr[n].get()]
        if len(coches) == len(instruments):
            cfg["selection"] = None
        else:
            if not coches and not any(f in ("mid", "mp3") for f in cfg.get("formats", [])):
                return
            cfg["selection"] = {cle_nom(n) for n in coches}
            cfg["selection_noms"] = coches
        cible["dossier"] = sortie
        if os.path.isdir(sortie):
            if choix_dossier.get() == "nouveau":
                cible["dossier"] = dossier_libre(sortie)
                cfg["ecraser"] = False
            else:
                cfg["ecraser"] = True
        w.unbind("<Return>")
        w.unbind("<Escape>")
        w.protocol("WM_DELETE_WINDOW", lambda: None)      # pas de fermeture pendant l'export
        vider()
        total = max(1, nb_etapes(cfg))
        ligne = ttk.Frame(corps)
        ligne.pack(fill="x", pady=(20, 6))
        roue = ttk.Label(ligne, text="◐", font=("Segoe UI Symbol", 22), foreground="#2563eb")
        roue.pack(side="left", padx=(0, 12))
        bloc = ttk.Frame(ligne)
        bloc.pack(side="left", fill="x", expand=True)
        lib = ttk.Label(bloc, text=T("Préparation…", "Preparing…"), font=("Segoe UI", 11, "bold"))
        lib.pack(anchor="w")
        info = ttk.Label(bloc, text="", foreground="#666")
        info.pack(anchor="w")
        barre = ttk.Progressbar(corps, maximum=total, mode="determinate")
        barre.pack(fill="x", pady=(8, 4))
        anim = ttk.Progressbar(corps, mode="indeterminate")
        anim.pack(fill="x")
        anim.start(12)
        ttk.Label(corps, text=T("MuseScore travaille en arrière-plan ; vous pouvez continuer à utiliser la partition.",
                                "MuseScore is working in the background; you can keep using the score."),
                  foreground="#666").pack(anchor="w", pady=(10, 0))

        file = queue.Queue()
        etat = {"n": 0, "t0": time.time(), "i": 0}

        def travail():
            try:
                res = exporter(chemin, cfg, etape=lambda t: file.put(("etape", t)), sortie=cible["dossier"])
                file.put(("fin", res))
            except SystemExit as e:
                file.put(("fin", (sortie, ["  ! " + str(e)])))
            except Exception:
                import traceback
                file.put(("fin", (sortie, [T("  ! Erreur inattendue :", "  ! Unexpected error:")]
                                  + traceback.format_exc().splitlines()[-6:])))

        threading.Thread(target=travail, daemon=True).start()

        def boucle():
            try:
                while True:
                    genre, val = file.get_nowait()
                    if genre == "etape":
                        etat["n"] += 1
                        barre["value"] = etat["n"] - 1
                        lib["text"] = val + "…"
                    else:
                        anim.stop()
                        page_resultat(*val)
                        return
            except queue.Empty:
                pass
            etat["i"] += 1
            roue["text"] = "◐◓◑◒"[etat["i"] % 4]
            ecoule = int(time.time() - etat["t0"])
            info["text"] = T("Étape %d / %d   ·   %d:%02d écoulées", "Step %d / %d   ·   %d:%02d elapsed") % (
                max(1, etat["n"]), total, ecoule // 60, ecoule % 60)
            w.after(150, boucle)

        boucle()

    # ---------------- 3. résultat ----------------
    def page_resultat(dossier, journal):
        vider()
        w.protocol("WM_DELETE_WINDOW", w.destroy)
        erreur = any(l.lstrip().startswith("!") for l in journal)
        if erreur:
            ttk.Label(corps, text=T("⚠ Export terminé avec des erreurs", "⚠ Export finished with errors"), font=("Segoe UI", 12, "bold"),
                      foreground="#b45309").pack(anchor="w", pady=(4, 6))
        else:
            ttk.Label(corps, text=T("✔ Export terminé", "✔ Export finished"), font=("Segoe UI", 12, "bold"),
                      foreground="#15803d").pack(anchor="w", pady=(4, 6))
        zone = tk.Text(corps, height=min(22, len(journal) + 1), width=110, wrap="word",
                       font=("Consolas", 9), relief="flat", background="#f6f6f6")
        zone.insert("1.0", "\n".join(journal))
        for i, l in enumerate(journal, start=1):
            if l.lstrip().startswith("!"):
                zone.tag_add("err", "%d.0" % i, "%d.end" % i)
        zone.tag_config("err", foreground="#b91c1c")
        zone.configure(state="disabled")
        zone.pack(fill="both", expand=True)

        ttk.Button(boutons, text=T("Fermer", "Close"), command=w.destroy).pack(side="right")
        b = ttk.Button(boutons, text=T("Ouvrir le dossier", "Open folder"), command=lambda: (ouvrir_dossier(dossier), w.destroy()))
        b.pack(side="right", padx=(0, 8))
        b.focus_set()
        w.bind("<Return>", lambda *_: (ouvrir_dossier(dossier), w.destroy()))
        w.bind("<Escape>", lambda *_: w.destroy())
        w.lift()

    if cfg.get("confirmation", True):
        page_confirmation()
    else:
        page_progression()
    w.after(50, lambda: (w.lift(), w.focus_force()))
    w.mainloop()
    return True


def notifier(titre, message, erreur=False):
    try:
        if platform.system() == "Windows":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, titre, 0x10 if erreur else 0x40)
        elif platform.system() == "Darwin":
            court = message.splitlines()[-1].replace('"', "'")
            subprocess.run(["osascript", "-e", 'display notification "%s" with title "%s"' % (court, titre)])
    except Exception:
        pass


def lire_entree_verif(morceaux):
    """Parties saisies dans l'éditeur : chemin d'un fichier JSON, ou JSON en UTF-8 écrit en
    hexadécimal, découpé en plusieurs arguments de la ligne de commande."""
    if len(morceaux) == 1 and os.path.isfile(morceaux[0]):
        with open(morceaux[0], encoding="utf-8") as f:
            return json.load(f)
    hexa = "".join(morceaux)
    try:
        return json.loads(bytes.fromhex(hexa).decode("utf-8"))
    except Exception:
        raise SystemExit(T("Parties saisies mal reçues (%d morceau(x), %d caractères, début « %s »)",
                           "Entered parts not received correctly (%d chunk(s), %d characters, start \"%s\")")
                         % (len(morceaux), len(hexa), hexa[:40]))


def verifier_tessitures(chemin, entree, sortie):
    """Bouton « Vérifier » de l'éditeur des parties transposées : mêmes contrôles que la fenêtre
    d'export, avec les parties saisies dans l'éditeur (pas encore enregistrées dans la partition).
    entree = {"voix": {propriété: valeur}, "jeton": …}, en JSON encodé façon URL (ou chemin d'un fichier JSON) ;
    résultat écrit en JSON dans « sortie », avec le même jeton."""
    res = {"parties": [], "alertes": []}
    try:
        cfg = charger_config(chemin)
        del ERREURS_PROPRIETES[:]                      # propriétés enregistrées : remplacées par l'éditeur
        donnees = lire_entree_verif(entree)
        res["jeton"] = donnees.get("jeton", "")
        saisies = donnees.get("voix", {})
        voix = {}
        for instrument, valeur in saisies.items():
            if not (valeur or "").strip():
                continue
            try:
                voix[instrument] = analyser_propriete(instrument, valeur)
            except SystemExit as e:
                res["alertes"].append(str(e))
        cfg["voix"] = voix
        lignes, _ = plan_export(chemin, cfg)
        for _, d in lignes:
            if d:
                res["parties"].append({"nom": d["nom"], "tessiture": d.get("tessiture", ""),
                                       "zones_hautes": d.get("zones_hautes") if d.get("basse") is not None else None})
        res["alertes"] += list(ERREURS_PROPRIETES) + list(ALERTES_TESSITURE)
    except SystemExit as e:
        res["alertes"].append(str(e))
    except Exception:
        import traceback
        res["alertes"].append(T("Erreur inattendue : ", "Unexpected error: ") + traceback.format_exc())
    with open(sortie, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)


def main():
    if "--verifier" in sys.argv:                       # --nom <partition> --verifier <entrée.json> <sortie.json>
        i = sys.argv.index("--verifier")
        entree, sortie = sys.argv[i + 1:-1], sys.argv[-1]
        try:
            cfg = json.load(open(FICHIER_CONFIG, encoding="utf-8"))
            chemin = trouver_partition(cfg, sys.argv[1:i])
            attendre_fin_enregistrement(chemin)
        except SystemExit as e:
            with open(sortie, "w", encoding="utf-8") as f:
                try:
                    jeton = lire_entree_verif(entree).get("jeton", "")
                except BaseException:
                    jeton = ""
                json.dump({"parties": [], "alertes": [str(e)], "jeton": jeton}, f, ensure_ascii=False)
            return
        verifier_tessitures(chemin, entree, sortie)
        return
    try:
        cfg = json.load(open(FICHIER_CONFIG, encoding="utf-8"))
        chemin = trouver_partition(cfg, sys.argv[1:])
        attendre_fin_enregistrement(chemin)
        cfg = charger_config(chemin)
        if fenetre(chemin, cfg):
            return
        # mode simple (tkinter absent)
        sortie, journal = exporter(chemin, cfg)
        texte = "\n".join(journal)
        print(texte)
        erreur = any(l.lstrip().startswith("!") for l in journal)
        notifier("Export MuseScore" + (T(" – avec erreurs", " – with errors") if erreur else ""), texte, erreur)
        if cfg.get("ouvrir_dossier", True) and not erreur:
            ouvrir_dossier(sortie)
    except SystemExit as e:
        print(e)
        notifier(T("Export MuseScore – erreur", "Export MuseScore – error"), str(e), True)
        sys.exit(1)
    except Exception:
        import traceback
        notifier(T("Export MuseScore – erreur inattendue", "Export MuseScore – unexpected error"), traceback.format_exc(), True)
        sys.exit(2)


if __name__ == "__main__":
    main()
