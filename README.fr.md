# Export global — plugin pour MuseScore Studio 4

**Un raccourci clavier, et tout le matériel d'un morceau est prêt** : conducteur, parties, parties transposées pour d'autres instruments, PDF, PNG, MIDI et MP3.

Conçu pour les fanfares, harmonies et ensembles à vent, où la même voix doit souvent être distribuée à plusieurs instruments : une partie de flûte aussi en Sib pour une clarinette, une partie de sousaphone aussi en clé de sol pour un saxophone baryton, etc. Ces parties sont fabriquées à l'export, **sans ajouter d'instrument à la partition**.

> **Langue :** le plugin suit la langue de l'interface de MuseScore : français si MuseScore est en français, anglais sinon. Le réglage `"langue"` permet d'imposer `"fr"` ou `"en"` (voir *Réglages*).

---

## Fonctionnalités

- **Export en un geste** du conducteur et de toutes les parties.
- **Parties transposées** : une portée de la partition peut donner une ou plusieurs parties pour d'autres instruments, avec une autre tonalité, une autre clé ou un autre décalage d'octave. Elles sont décrites dans les propriétés de la partition, à la main ou avec l'éditeur fourni (« Export global – Parties transposées »).
- **Même mise en page** : une partie transposée reprend la mise en page de sa partie d'origine.
- **Choix des formats** par cases à cocher :
  - PDF unique (conducteur + parties) ;
  - PDF séparés ;
  - PNG ;
  - MIDI ;
  - MP3.
- **Choix des instruments** : tous, un seul ou plusieurs, y compris le conducteur et les parties transposées.
- **Fenêtre de confirmation** avant l'export :
  - la liste des parties transposées prévues, avec la tessiture lue de chacune ;
  - une alerte si une partie semble écrite à la mauvaise octave.
- **Ré-export sans risque** : on choisit d'écraser l'export précédent (seuls les formats et les instruments cochés sont remplacés) ou d'en créer un nouveau, « … (2) ».
- **La partition n'est jamais modifiée.** Les parties transposées sont fabriquées dans une copie temporaire.
- **Export en arrière-plan.** MuseScore reste utilisable pendant l'export. Une fenêtre suit la progression, puis affiche un récapitulatif.
- **Une partie d'une seule page** n'a pas de numéro de page.

---

## Installation

### 1. Python 3

Le plugin s'appuie sur un script Python.

- **Windows** : installer Python 3 depuis [python.org](https://www.python.org/downloads/), en **gardant la case « py launcher » cochée**.
- **macOS / Linux** : `python3` doit être disponible. Ces systèmes n'ont pas encore été testés.

Aucun autre module n'est nécessaire. Pour le PDF unique, le module `pypdf` est installé automatiquement au premier usage. En cas d'échec : `py -m pip install pypdf`.

### 2. Copier le plugin

Copier le dossier **`ExportGlobal`** dans le dossier des plugins de MuseScore. Ce dossier est indiqué dans *Préférences > Général > Dossiers > Plugins*, par défaut `Documents\MuseScore4\Plugins`. Ne jamais le copier dans `C:\Program Files`.

```
Plugins\
└── ExportGlobal\
    ├── export_global.qml
    ├── export_musescore.py
    ├── parties_config.json
    ├── parties_transposees.qml
    └── parties_transposees.js
```

### 3. Activer le plugin et choisir un raccourci

1. *Plugins > Gérer les plugins* : cliquer sur **Export global**, puis **Activer**. Faire de même pour **Export global – Parties transposées** (l'éditeur des parties transposées).
2. **Modifier le raccourci**, par exemple **Ctrl+Maj+X**. Ce raccourci n'existe que dans MuseScore et n'entre pas en conflit avec Windows.

---

## Utilisation

1. Ouvrir la partition. Elle doit avoir été enregistrée au moins une fois.
2. Appuyer sur le raccourci, ou passer par *Plugins > Export global*.
3. La partition est enregistrée, puis la **fenêtre d'export** s'ouvre :
   - **Parties transposées** : l'arbre des instruments de la partition et des parties qui en seront tirées, avec la tonalité, la clé et la tessiture lue.
   - **Formats à exporter** : les cases à cocher. Le choix est mémorisé pour la fois suivante.
   - **Instruments à exporter** : le bouton **Instruments…** ouvre la liste à cocher. La case **Tous les instruments** coche ou décoche tout. La liste est groupée en Conducteur, Parties et Parties transposées.
   - **Dossier d'export** : si un export existe déjà, on choisit de l'écraser ou d'en créer un nouveau.
4. Cliquer sur **Exporter**. On peut continuer à travailler dans MuseScore pendant l'export.
5. À la fin, cliquer sur **Ouvrir le dossier**.

### Fichiers produits

Dans `<titre> - export\`, à côté du `.mscz` :

| Fichier | Contenu |
|---|---|
| `<titre> - conducteur et parties.pdf` | Conducteur et toutes les parties dans un seul PDF |
| `<titre> - parties choisies.pdf` | PDF unique d'un export limité à certains instruments |
| `<titre>.pdf` | Conducteur |
| `<titre> - Trompette.pdf` | Une partie de la partition |
| `<titre> - Flûte Bb clef de sol.pdf` | Une partie transposée |
| `<titre>-1.png`, `-2.png`… | Pages en images, `<titre>.png` s'il n'y a qu'une page |
| `<titre>.mid`, `<titre>.mp3` | Son du conducteur |

Lors d'un export limité à certains instruments, les fichiers des autres instruments déjà présents dans le dossier sont conservés.

---

## Décrire les parties transposées

### Avec l'éditeur

*Plugins > Export global – Parties transposées* ouvre la liste des parties de la partition :

![Éditeur des parties transposées](screenshots/transposed-parts-editor.png)

- **+** à côté d'une partie ajoute une partie transposée tirée de cet instrument ;
- pour chacune : **nom** de la partie (vide = automatique), **tonalité**, **clé** et **octave** dans des listes ;
- case **Remonter les graves** (mot `basse` dans la propriété) et **note la plus grave (réelle)** : pour un instrument qui descend moins bas que la voix d'origine, par exemple une voix de tuba jouée au sax baryton ; inutile pour une basse. Voir « Transposition basse » ci-dessous. La note se tape (`lab0` ou `Ab1`) ou se choisit dans le menu **▾** (sax baryton, sax basse, clarinette basse…). L'équivalent dans l'autre notation s'affiche à côté, en rouge si la note est invraisemblablement grave ; vide = réb1 (Db2) ;
- le nom final de chaque partie s'affiche à droite ; deux parties du même nom sont signalées ;
- **Vérifier les tessitures** enregistre la partition puis fait les mêmes contrôles que la fenêtre d'export, avec les parties telles qu'elles sont saisies : la tessiture lue s'affiche à droite de chaque partie, et les alertes (octave douteuse, notes sous le sib grave d'un saxophone ou sous le mi grave réel d'une basse (tuba, sousaphone, basse électrique : fa# écrit pour une basse en Sib), passages montés en « basse ») sous la liste ;
- **✕** supprime une partie transposée, **Enregistrer** écrit le tout dans les propriétés de la partition (annulable avec Ctrl+Z).

Les parties sont enregistrées dans les propriétés de la partition (*Fichier > Propriétés de la partition*) : voir « Syntaxe des propriétés » en fin de document. Si un instrument a été renommé, l'éditeur propose de supprimer les anciennes propriétés qui ne correspondent plus à rien.

### Repères pour les instruments courants

Dans l'éditeur, la valeur se lit dans l'ordre des colonnes : tonalité, clé, octave (`Sib sol +1` = Sib, sol, +1).

| Instrument | Valeur |
|---|---|
| Trompette, clarinette, bugle | `Sib sol` |
| Sax soprano | `Sib sol` |
| Sax ténor, trombone ou euphonium en clé de sol | `Sib sol +1` |
| Clarinette basse | `Sib sol +1` |
| Basse Sib (tuba, sousaphone) en clé de sol | `Sib sol +2` |
| Sax alto, cor alto Mib | `Mib sol` |
| Sax baryton, basse Mib en clé de sol | `Mib sol +1` |
| Sax basse (d'après une voix de tuba) | `Sib sol +2 basse lab0` |
| Cor | `Fa sol` |
| Trombone, euphonium, tuba en clé de fa (sons réels) | `Ut fa` |

### Transposition « basse » (voix de basse pour baryton…)

Une voix de tuba descend souvent plus bas que ce que peut jouer un sax baryton. Plutôt que d'écrire toute la partie une octave plus haut, ajouter le mot `basse` :

```
baryton basse = Mib sol +1 basse
```

- La partie est écrite à l'octave indiquée (`+1` = vraie transposition du sax baryton), et **seules les phrases trop graves montent d'une octave**. Le plugin change d'octave de préférence sur un silence, jamais au milieu d'une note liée, et monte une phrase en entier plutôt qu'une note isolée, sans créer de grand saut au milieu d'une phrase. Exception : quand la note trop grave est le bas d'un **saut d'octave** (la la grave après un la), seules les notes du saut montent et la phrase garde sa hauteur. Un début de section (repère, double barre, barre de reprise, D.S.) est l'endroit préféré pour changer de registre.
- Note réelle la plus grave par défaut : **réb1** (Db2 : le sib grave écrit du sax baryton). Pour une autre limite, écrire la note **réelle** la plus grave après `basse` : `basse lab0` pour un sax basse (son sib grave écrit). En notation française do3 = do central ; avec une lettre (notation anglaise), C4 = do central, donc la même note s'écrit une octave plus haut : `lab0` = `Ab1`, `sib0` = `Bb1`.
- Alertes dans la fenêtre d'export : note la plus grave invraisemblable (confusion d'octave), et, pour les saxophones (nom contenant « sax », ou « baryton » en Mib), notes écrites sous le sib grave, avec la note `basse` à mettre.
- La fenêtre d'export indique les mesures montées à l'octave haute.

**Corriger les choix de l'automatique** : sur la portée d'origine (le tuba), ajouter un texte de portée (Ctrl+T), puis le rendre invisible (touche V) :

| Texte | Effet, jusqu'au repère suivant |
|---|---|
| `O+` | octave haute |
| `O-` | octave de base : la phrase n'est pas déplacée, seules les notes trop graves montent, une par une |
| `O` | retour au choix automatique |

Les repères invisibles ne sont pas imprimés dans les PDF et PNG, et le plugin les retire des parties transposées. Seules les transpositions `basse` en tiennent compte.

**Vérifier la colonne « Tessiture lue »** de la fenêtre d'export. Elle indique les notes extrêmes telles qu'elles seront écrites, en notation française : do3 = do central. Une alerte s'affiche si une partie paraît trop aiguë ou trop grave pour sa clé : c'est souvent un `+1` ou un `-1` à ajouter ou à retirer.

---

## Réglages (facultatif)

Le fichier `parties_config.json`, dans le dossier du plugin :

| Clé | Rôle | Par défaut |
|---|---|---|
| `"langue"` | Langue de l'interface : `"auto"` (langue de MuseScore), `"fr"` ou `"en"` | `"auto"` |
| `"clef_dans_nom"` | `false` pour ne pas ajouter la clé au nom des parties transposées (« Trompette C » au lieu de « Trompette C clef de sol ») | `true` |
| `"confirmation"` | `false` pour exporter directement, sans fenêtre de confirmation | `true` |
| `"formats"` | Formats cochés par défaut : `pdfunique`, `pdf`, `png`, `mid`, `mp3` | les derniers utilisés |
| `"png_dpi"` | Résolution des PNG en dpi (150 : page A4 de 1754 × 1240 px, environ 200 Ko ; 300 pour une impression plus fine) | `150` |
| `"mise_en_page_conducteur"` | Parties jamais mises en page (non enregistrées dans la partition) : reprendre le format de page, les marges, la taille de portée et l'espacement des systèmes du conducteur au lieu du style par défaut de MuseScore. `false` pour garder le style par défaut | `true` |
| `"dossier_sortie"` | Nom du dossier d'export | `"{titre} - export"` |
| `"musescore"` | Chemin de `MuseScore4.exe`, si non trouvé automatiquement | (automatique) |
| `"voix"` | Parties transposées par défaut, pour les partitions sans propriétés | `{}` |
| `"sommaire_pdf"` | Sommaire en première page du PDF unique « conducteur et parties » : une ligne par partie avec son numéro de page, cliquable, et les mêmes entrées en signets | `true` |
| `"paroles_midi"` | Paroles écrites dans le MIDI du conducteur (lecteurs karaoké comme Van Basco) : `"auto"` = la première portée qui a des paroles, ou le nom (ou un morceau du nom) d'un instrument / d'une piste MIDI, `"toutes"` = toutes les portées, `"aucune"` = aucune. Les accents sont réencodés pour les lecteurs Windows, et à chaque passage d'une reprise seul le couplet correspondant est gardé (couplet 1 la première fois, couplet 2 la deuxième…) | `"auto"` |
| `"notes_graves"` | Menu **▾** de l'éditeur (note la plus grave des transpositions « basse ») : liste de `{"nom": "Sax basse (sib grave écrit)", "nom_en": "Bass sax (written low Bb)", "note": "lab0"}`. La note est la note **réelle**, en `lab0` (do3 = do central) ou `Ab1` (C4 = do central) ; `nom_en` est facultatif. On peut ajouter, retirer ou réordonner les entrées | sax baryton, sax basse, sax ténor, clarinette basse, trombone |

Si le lanceur `pyw` n'est pas trouvé, indiquer le chemin de `pythonw.exe` dans `export_global.qml`, à la ligne `property string python`.

---

## Limites connues

- Les changements de clé en cours de morceau ne sont pas recopiés dans les parties transposées.
- Un instrument à plusieurs portées (piano, harpe…) ne peut pas servir de source à une partie transposée.
- Testé sous Windows avec MuseScore Studio 4.7. macOS et Linux n'ont pas encore été testés.

---

## Dépannage

| Problème | Solution |
|---|---|
| Rien ne se passe au raccourci | Vérifier que Python est installé avec le « py launcher » et que le plugin est activé |
| « Partition introuvable » | Enregistrer la partition une première fois (*Fichier > Enregistrer sous*) |
| « Aucune partie transposée » | Vérifier que le nom de la propriété est exactement celui de l'instrument ou de sa partie |
| « mot non compris » | Une valeur de propriété contient un mot inconnu : vérifier tonalité, clé et octave |
| Pas de PDF unique | Installer le module PDF : `py -m pip install pypdf` |

---

## Syntaxe des propriétés

L'éditeur enregistre les parties transposées **dans la partition elle-même**, sous forme de propriétés visibles dans *Fichier > Propriétés de la partition*. Elles suivent le fichier quand on le copie, l'envoie ou le renomme. Cette section décrit leur format : utile pour les lire, les corriger ou les écrire sans l'éditeur (bouton **Nouvelle propriété**).

Chaque propriété comporte :

- **Nom** : le nom de l'instrument tel qu'il apparaît dans la partition, par exemple `Flûte` ou `Sousaphone`, ou le nom de sa partie (onglet de la partie, par exemple `Clarinette` pour l'instrument « Clarinette en Sib »).
- **Valeur** : une ou plusieurs parties séparées par `;`, chacune sous la forme :

```
[Nom de la partie =] Tonalité  Clé  [décalage d'octave]
```

### Exemples

| Propriété | Valeur | Parties obtenues |
|---|---|---|
| `Flûte` | `Sib sol ; Sax alto = Mib sol` | Flûte Bb clef de sol, Sax alto |
| `Trombone` | `Sib fa ; Ut sol +1` | Trombone Bb clef de fa, Trombone C clef de sol |
| `Sousaphone` | `Basse Ut = Ut fa8 ; Basse Sib = Sib sol15 ; Baryton = Mib sol15 -1` | trois parties de basse |

### Vocabulaire

| Élément | Valeurs acceptées |
|---|---|
| **Tonalité** (1er mot) | `Ut`/`Do`/`C`, `Sib`/`Bb`, `Mib`/`Eb`, `Fa`/`F`, `La`/`A`, `Sol`/`G` |
| **Clé** | `sol`, `fa`, `ut3`, `ut4`. Clés octaviées : `sol8`, `fa8` (8 plus bas), `sol15`, `fa15` (15 plus bas) |
| **Octave** | `+1`, `+2`, `-1`… en plus de la transposition de l'instrument |
| **basse** (facultatif) | `basse` ou `basse lab0` : voir « Transposition basse » plus haut |

- Le premier mot est toujours la tonalité. « Sol fa » veut donc dire : instrument en Sol, clé de fa.
- Avec « Nom = … », la partie porte exactement ce nom (« Sax alto = Mib sol » donne « Sax alto »). Sans nom, celui de l'instrument est complété automatiquement par la tonalité et la clé, par exemple « Trombone Bb clef de sol ». Si la tonalité ou la clé figure déjà dans le nom (« Basse Bb »), elle n'est pas répétée. Avec `"clef_dans_nom": false`, la clé n'est pas ajoutée au nom.
- Ces propriétés sont **enregistrées dans le `.mscz`** : elles suivent la partition si on la copie, l'envoie ou la renomme.

---

## Licence

Distribué sous **licence MIT** : libre d'utiliser, de modifier et de redistribuer, y compris à des fins commerciales, en conservant la mention de copyright. Voir le fichier [`LICENSE`](LICENSE).

Copyright (c) 2026 Thomas Boulenger
