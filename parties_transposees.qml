//=============================================================================
//  Export global — Parties transposées / Transposed parts — MuseScore 4.7
//  Copyright (c) 2026 Thomas Boulenger — licence MIT (voir le fichier LICENSE)
//  Éditeur des propriétés de la partition qui décrivent les parties transposées
//  (Fichier > Propriétés de la partition), utilisées par « Export global ».
//=============================================================================

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import MuseScore 3.0
import FileIO 3.0
import "parties_transposees.js" as P

MuseScore {
    id: plugin
    version: "1.4.1"
    title: "Export global – Parties transposées"
    description: "Edit the transposed parts exported by Export global (stored in the score properties). / Modifier les parties transposées exportées par Export global (enregistrées dans les propriétés de la partition)."
    pluginType: "dialog"
    requiresScore: true
    width: 1060
    height: 560

    property bool fr: String(Qt.uiLanguage || Qt.locale().name).substring(0, 2) === "fr"
    function t(f, e) { return fr ? f : e }

    property var graves: P.GRAVES       // menu des notes les plus graves (parties_config.json)
    property var parties: []          // {titre, instrument, cle, valeur, erreur}
    ListModel { id: orphelines }      // propriétés qui ne désignent plus aucun instrument {nom, valeur, supprimer}
    property string alerte: ""
    // bouton « Vérifier les tessitures » : résultats de export_musescore.py --verifier
    property var resultats: ({})      // nom de partie (minuscules) -> tessiture lue
    property var alertesTess: []
    property var zonesHautes: []
    property bool verifie: false

    property alias modele: lignes
    Connections {                     // tout ajout ou retrait de ligne relance le contrôle des noms
        target: lignes
        function onCountChanged() { Qt.callLater(plugin.verifier) }
    }
    ListModel { id: lignes }          // en-têtes de partie (genre "partie") et transpositions (genre "ligne")

    // ---------------------------------------------------------------- lecture
    function nomsDesExtraits() {
        // nom de piste de l'instrument -> nom de la partie (onglet), ex. « Clarinette en Sib » -> « Clarinette »
        var res = {};
        try {
            for (var i = 0; i < curScore.excerpts.length; i++) {
                var e = curScore.excerpts[i];
                var ps = e.partScore;
                if (ps && ps.parts.length === 1 && e.title)
                    res[ps.parts[0].partName] = e.title;
            }
        } catch (err) {
            console.log("Parties transposées : extraits illisibles", err);
        }
        return res;
    }

    function dossierDuPlugin() {
        var chemin = decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, ""));
        if (/^\/[A-Za-z]:/.test(chemin))
            chemin = chemin.substring(1);                      // Windows : « /C:/… » -> « C:/… »
        return chemin.replace(/\/$/, "");
    }

    // liste « notes_graves » de parties_config.json (à côté du plugin) ; sinon liste intégrée
    FileIO { id: fichierConfig }
    FileIO { id: fichierVerif }
    QProcess { id: proc }
    function chargerGraves() {
        try {
            var url = Qt.resolvedUrl("parties_config.json").toString();
            var chemin = decodeURIComponent(url.replace(/^file:\/\//, ""));
            if (/^\/[A-Za-z]:/.test(chemin))
                chemin = chemin.substring(1);                  // Windows : « /C:/… » -> « C:/… »
            fichierConfig.source = chemin;
            var texte = fichierConfig.read();
            var liste = P.gravesDepuisConfig(texte);
            if (liste)
                graves = liste;
            // propriétés orphelines relevées par le dernier export global de cette partition
            orphelines.clear();
            var o = (JSON.parse(texte).proprietes_orphelines || {})[curScore.scoreName] || [];
            for (var i = 0; i < o.length; i++) {
                var v = curScore.metaTag(o[i]);
                if (v && String(v).trim())
                    orphelines.append({nom: o[i], valeur: String(v), supprimer: true});
            }
        } catch (err) {
            console.log("Parties transposées : parties_config.json illisible", err);
        }
    }

    function charger() {
        chargerGraves();
        lignes.clear();
        var extraits = nomsDesExtraits();
        var liste = [];
        for (var i = 0; i < curScore.parts.length; i++) {
            var p = curScore.parts[i];
            var instrument = p.longName || p.partName || "";
            if (!instrument)
                continue;
            if ((p.instrumentId || "").indexOf("drum.") === 0 || p.hasDrumStaff)
                continue;                                     // percussions : pas de transposition
            if (p.endTrack - p.startTrack > 4)
                continue;                                     // plusieurs portées : ignoré par l'export
            var titre = extraits[p.partName] || instrument;
            // propriété existante : nom de la partie, de l'instrument, ou « parties <nom> »
            var candidats = [titre, instrument, p.partName];
            var noms = [];
            for (var c = 0; c < candidats.length; c++)
                if (candidats[c] && noms.indexOf(candidats[c]) < 0)
                    noms.push(candidats[c]);
            var cle = "", valeur = "";
            var essais = [];
            for (c = 0; c < noms.length; c++)
                essais.push(noms[c], "parties " + noms[c], "partie " + noms[c], "parts " + noms[c]);
            for (c = 0; c < essais.length && !cle; c++) {
                var v = curScore.metaTag(essais[c]);
                if (v && String(v).trim()) {
                    cle = essais[c];
                    valeur = String(v);
                }
            }
            var lu = P.lire(valeur);
            cle = cle || titre;
            // nom de base des parties sans nom : celui de la propriété (comme export_musescore.py)
            var base = cle.replace(/^(parties?|parts?)\s*[:\-]?\s+/i, "");
            var info = {titre: titre, instrument: instrument, cle: cle, base: base, valeur: valeur,
                        erreur: lu.erreur};
            liste.push(info);
            lignes.append({genre: "partie", pidx: liste.length - 1, titre: titre,
                           info: (instrument !== titre ? instrument : "")
                                 + (lu.erreur ? (instrument !== titre ? " — " : "")
                                    + t("propriété non comprise : ", "property not understood: ") + lu.erreur : ""),
                           nom: "", ton: 0, cle: 0, oct: 0, basse: "", grave: ""});
            for (var k = 0; k < lu.lignes.length; k++) {
                var l = lu.lignes[k];
                lignes.append({genre: "ligne", pidx: liste.length - 1, titre: "", info: "",
                               nom: l.nom, ton: l.ton, cle: l.cle, oct: l.oct, basse: l.basse,
                               grave: l.basse.indexOf(" ") > 0 ? l.basse.substring(l.basse.indexOf(" ") + 1) : ""});
            }
        }
        parties = liste;
        verifier();
    }

    // ---------------------------------------------------------------- édition
    function ajouter(indexEntete) {
        var i = indexEntete + 1;
        while (i < lignes.count && lignes.get(i).genre === "ligne")
            i++;
        var pidx = lignes.get(indexEntete).pidx;
        lignes.insert(i, {genre: "ligne", pidx: pidx, titre: "", info: "", nom: "", ton: 0, cle: 0, oct: 0, basse: "", grave: ""});
        verifier();
    }

    // case « basse » et note la plus grave -> propriété « basse » / « basse lab0 »
    function majBasse(i, coche, note) {
        note = (note || "").trim();
        lignes.setProperty(i, "grave", note);
        lignes.setProperty(i, "basse", coche ? (note ? "basse " + note : "basse") : "");
    }

    function supprimer(i) {
        lignes.remove(i);
        Qt.callLater(verifier);       // la ligne supprimée n'existe plus : contrôle relancé après coup
    }

    function lignesDe(pidx) {
        var res = [];
        for (var i = 0; i < lignes.count; i++) {
            var l = lignes.get(i);
            if (l.genre === "ligne" && l.pidx === pidx)
                res.push({nom: l.nom, ton: l.ton, cle: l.cle, oct: l.oct, basse: l.basse});
        }
        return res;
    }

    function apercu(i) {
        var l = lignes.get(i);
        if (!l || l.genre !== "ligne" || !parties[l.pidx])
            return "";
        var n = P.nomFinal(parties[l.pidx].base, l, fr);
        var tess = resultats[n.toLowerCase()];
        return "→ " + n + (tess ? "    " + tess : "");
    }

    function verifier() {
        if (verifie) {                // une modification rend la dernière vérification caduque
            verifie = false;
            resultats = ({});
            alertesTess = [];
            zonesHautes = [];
        }
        var vus = {}, msg = "";
        for (var i = 0; i < parties.length; i++)
            vus[parties[i].titre.toLowerCase()] = parties[i].titre;
        for (i = 0; i < lignes.count && !msg; i++) {
            var l = lignes.get(i);
            if (l.genre !== "ligne")
                continue;
            if (P.nomInvalide(l.nom)) {
                msg = t("Le nom « %1 » ne doit contenir ni « = » ni « ; ».",
                        "The name \"%1\" must not contain \"=\" or \";\".").arg(l.nom);
                break;
            }
            if (l.basse && P.noteInvalide(l.grave)) {
                msg = t("Note la plus grave « %1 » non comprise : écrire par exemple lab0 (do3 = do central) ou Ab1 (C4 = do central).",
                        "Lowest note \"%1\" not understood: write e.g. Ab1 (C4 = middle C) or lab0 (do3 = middle C).").arg(l.grave);
                break;
            }
            var n = P.nomFinal(parties[l.pidx].base, l, fr);
            if (vus[n.toLowerCase()]) {
                msg = t("Deux parties s'appelleraient « %1 » : changez un des noms.",
                        "Two parts would be called \"%1\": change one of the names.").arg(n);
                break;
            }
            vus[n.toLowerCase()] = n;
        }
        alerte = msg;
    }

    // ---------------------------------------------------------------- vérification des tessitures
    // Mêmes contrôles que la fenêtre d'Export global, avec les parties telles qu'elles sont saisies ici.
    // texte -> UTF-8 en hexadécimal, en morceaux de 200 caractères (que des chiffres et des lettres
    // sur la ligne de commande : rien que Windows ou le lanceur Python puisse interpréter)
    function enHexa(texte) {
        var u = encodeURIComponent(texte), h = "";
        for (var i = 0; i < u.length; i++) {
            if (u[i] === "%") {
                h += u.substr(i + 1, 2).toLowerCase();
                i += 2;
            } else {
                var c = u.charCodeAt(i).toString(16);
                h += c.length < 2 ? "0" + c : c;
            }
        }
        var morceaux = [];
        for (i = 0; i < h.length; i += 200)
            morceaux.push(h.substr(i, 200));
        return morceaux;
    }

    function verifierTessitures() {
        verifier();
        if (alerte)
            return;
        cmd("file-save");                                     // Python lit les notes dans le fichier
        var voix = {};
        for (var i = 0; i < parties.length; i++)
            voix[parties[i].cle] = P.ecrire(lignesDe(i), fr);
        var dossier = dossierDuPlugin();
        var sortie = dossier + "/verif_sortie.json";
        // parties saisies passées sur la ligne de commande (encodées : ni guillemets ni accents) ;
        // le jeton permet de ne pas lire un résultat d'une vérification précédente
        var jeton = String(Date.now());
        var args = [dossier + "/export_musescore.py", "--nom", curScore.scoreName, "--verifier"]
                   .concat(enHexa(JSON.stringify({voix: voix, jeton: jeton}))).concat([sortie]);
        if (Qt.platform.os === "windows")
            proc.startWithArgs("pyw", ["-3"].concat(args));
        else
            proc.startWithArgs("python3", args);
        proc.waitForFinished(120000);
        var res;
        try {
            fichierVerif.source = sortie;
            res = JSON.parse(fichierVerif.read());
            if (res.jeton !== jeton)
                throw "ancien résultat";
        } catch (err) {
            res = {parties: [], alertes: [t("La vérification n'a pas abouti (Python introuvable ?).",
                                            "The check did not complete (Python not found?).")]};
        }
        var r = {}, zones = [];
        for (i = 0; i < res.parties.length; i++) {
            var p = res.parties[i];
            r[p.nom.toLowerCase()] = p.tessiture;
            if (p.zones_hautes !== null && p.zones_hautes !== undefined)
                zones.push(t("« %1 » : octave haute %2", "\"%1\": upper octave %2")
                           .arg(p.nom).arg(p.zones_hautes || t("nulle part", "nowhere")));
        }
        resultats = r;
        alertesTess = res.alertes;
        zonesHautes = zones;
        verifie = true;
    }

    // ---------------------------------------------------------------- écriture
    function enregistrer() {
        verifier();
        if (alerte)
            return;
        curScore.startCmd();
        for (var i = 0; i < parties.length; i++) {
            var p = parties[i];
            var valeur = P.ecrire(lignesDe(i), fr);
            // propriété rangée sous un ancien nom (« Trombone » pour la partie « Voix 2 Ut ») :
            // elle passe sous le nom de la partie, l'ancienne est vidée
            var renommer = p.cle !== p.titre && p.valeur && !(String(curScore.metaTag(p.titre) || "").trim());
            if (renommer) {
                curScore.setMetaTag(p.titre, valeur);
                curScore.setMetaTag(p.cle, "");
            } else if (valeur !== P.ecrire(P.lire(p.valeur).lignes, fr)) {
                // on ne réécrit que ce qui a changé (la mise en forme d'origine est gardée sinon)
                curScore.setMetaTag(p.cle, valeur);
            }
        }
        for (i = 0; i < orphelines.count; i++)
            if (orphelines.get(i).supprimer)
                curScore.setMetaTag(orphelines.get(i).nom, "");
        curScore.endCmd();
        quit();
    }

    onRun: charger()

    // ---------------------------------------------------------------- interface
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 8

        Label {
            text: t("Parties transposées de « %1 »", "Transposed parts of \"%1\"").arg(curScore ? curScore.scoreName : "")
            font.bold: true
            font.pixelSize: 16
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            color: "#666666"
            text: t("« + » ajoute une partie transposée à partir de cet instrument. Sans nom, la partie prend le nom de l'instrument complété par la tonalité et la clé. Octave : en plus de la transposition de la tonalité. « Remonter les graves » : pour un instrument qui descend moins bas que la voix d'origine (voix de tuba jouée au sax baryton), pas pour une basse.",
                    "\"+\" adds a transposed part made from this instrument. Without a name, the part gets the instrument name followed by key and clef. Octave: on top of the key's transposition. \"Raise low notes\": for an instrument that does not go as low as the source part (tuba part played on baritone sax), not for a bass.")
        }

        RowLayout {                                   // titres des colonnes
            spacing: 6
            Item { Layout.preferredWidth: 24 }
            Label { text: t("Nom de la partie", "Part name"); font.bold: true; Layout.preferredWidth: 200 }
            Label { text: t("Tonalité", "Key"); font.bold: true; Layout.preferredWidth: 90 }
            Label { text: t("Clé", "Clef"); font.bold: true; Layout.preferredWidth: 160 }
            Label { text: "Octave"; font.bold: true; Layout.preferredWidth: 100 }
            Label { text: t("Remonter\nles graves", "Raise\nlow notes"); font.bold: true; Layout.preferredWidth: 80 }
            Label { text: t("Note la plus grave (réelle)", "Lowest note (concert)"); font.bold: true; Layout.preferredWidth: 190 }
        }

        ScrollView {
            id: defil
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true

            ColumnLayout {
                width: defil.availableWidth
                spacing: 4

                Label {
                    visible: lignes.count === 0
                    text: t("Aucun instrument transposable dans cette partition.", "No instrument to transpose in this score.")
                }

                Repeater {
                    model: lignes
                    delegate: RowLayout {
                        id: rang
                        Layout.fillWidth: true
                        spacing: 6
                        property bool entete: genre === "partie"
                        property int ligne: index     // onActivated(index) masque l'index de la ligne

                        // ---- en-tête : nom de la partie d'origine et bouton « + »
                        Button {
                            visible: rang.entete
                            text: "+"
                            Layout.preferredWidth: 24
                            Layout.preferredHeight: 24
                            ToolTip.visible: hovered
                            ToolTip.text: t("Ajouter une partie transposée", "Add a transposed part")
                            onClicked: plugin.ajouter(index)
                        }
                        Label {
                            visible: rang.entete
                            text: titre
                            font.bold: true
                            Layout.topMargin: 6
                        }
                        Label {
                            visible: rang.entete
                            text: info
                            color: "#888888"
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                            Layout.topMargin: 6
                        }

                        // ---- transposition
                        Item { visible: !rang.entete; Layout.preferredWidth: 24 }
                        TextField {
                            visible: !rang.entete
                            Layout.preferredWidth: 200
                            text: nom
                            placeholderText: t("(automatique)", "(automatic)")
                            onTextEdited: { lignes.setProperty(index, "nom", text); plugin.verifier() }
                        }
                        ComboBox {
                            visible: !rang.entete
                            Layout.preferredWidth: 90
                            model: fr ? P.TONS_FR : P.TONS_EN
                            currentIndex: ton
                            onActivated: { lignes.setProperty(rang.ligne, "ton", currentIndex); plugin.verifier() }
                        }
                        ComboBox {
                            visible: !rang.entete
                            Layout.preferredWidth: 160
                            model: fr ? P.CLES_TEXTE_FR : P.CLES_TEXTE_EN
                            currentIndex: cle
                            onActivated: { lignes.setProperty(rang.ligne, "cle", currentIndex); plugin.verifier() }
                        }
                        SpinBox {
                            visible: !rang.entete
                            Layout.preferredWidth: 100
                            from: -3
                            to: 3
                            value: oct
                            textFromValue: function(v) { return v > 0 ? "+" + v : String(v) }
                            valueFromText: function(s) { return parseInt(s, 10) || 0 }
                            onValueModified: lignes.setProperty(index, "oct", value)
                        }
                        CheckBox {
                            visible: !rang.entete
                            Layout.preferredWidth: 80
                            checked: basse !== ""
                            ToolTip.visible: hovered
                            ToolTip.text: t("Remonter les graves : la partie est écrite à l'octave choisie, mais les passages trop graves pour l'instrument (sous %1 réel) montent d'une octave. Exemple : une voix de tuba jouée au sax baryton. Inutile pour une basse, qui descend aussi bas que la voix d'origine. Repères O+ / O- / O invisibles sur la portée d'origine pour corriger.",
                                            "Raise low notes: the part is written at the chosen octave, but passages too low for the instrument (below concert %1) go up one octave. Example: a tuba part played on baritone sax. Not needed for a bass, which goes as low as the source part. Invisible O+ / O- / O staff texts on the source staff to adjust.")
                                          .arg(basse.indexOf(" ") > 0 ? basse.substring(basse.indexOf(" ") + 1) : (fr ? "réb1" : "Db2"))
                            onToggled: { plugin.majBasse(rang.ligne, checked, grave); plugin.verifier() }
                        }
                        // ---- note la plus grave (transposition « basse »)
                        RowLayout {
                            visible: !rang.entete
                            Layout.preferredWidth: 190
                            spacing: 2
                            enabled: basse !== ""
                            TextField {
                                Layout.preferredWidth: 62
                                text: grave
                                placeholderText: fr ? "réb1" : "Db2"
                                ToolTip.visible: hovered
                                ToolTip.text: t("Note RÉELLE la plus grave de l'instrument. Vide = réb1 (Db2), le sib grave écrit du sax baryton. En français do3 = do central (lab0) ; avec une lettre, C4 = do central (Ab1).",
                                                "Lowest CONCERT note of the instrument. Empty = Db2 (réb1), the baritone sax's written low Bb. With a letter, C4 = middle C (Ab1); in French notation do3 = middle C (lab0).")
                                onTextEdited: { plugin.majBasse(rang.ligne, true, text); plugin.verifier() }
                            }
                            Button {
                                text: "▾"
                                Layout.preferredWidth: 24
                                ToolTip.visible: hovered
                                ToolTip.text: t("Notes les plus graves usuelles", "Usual lowest notes")
                                onClicked: menuGraves.open()
                                Menu {
                                    id: menuGraves
                                    width: 340
                                    Repeater {
                                        model: plugin.graves.length
                                        MenuItem {
                                            text: (fr ? plugin.graves[index].fr : plugin.graves[index].en) + " : "
                                                  + P.nomHauteur(plugin.graves[index].note, fr)
                                            onTriggered: {
                                                plugin.majBasse(rang.ligne, true, P.nomHauteur(plugin.graves[index].note, fr));
                                                plugin.verifier()
                                            }
                                        }
                                    }
                                }
                            }
                            Label {
                                Layout.fillWidth: true
                                text: P.noteInvalide(grave) ? "?" : P.noteTropGrave(grave)
                                      ? P.equivalent(grave) + t(" ⚠ trop grave", " ⚠ too low") : P.equivalent(grave)
                                color: P.noteInvalide(grave) || P.noteTropGrave(grave) ? "#b00020" : "#666666"
                                elide: Text.ElideRight
                            }
                        }
                        Label {
                            visible: !rang.entete
                            text: { nom; ton; cle; oct; basse; plugin.resultats; return apercu(index) }
                            color: "#2a6f2a"
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                        Button {
                            visible: !rang.entete
                            text: "✕"
                            Layout.preferredWidth: 28
                            ToolTip.visible: hovered
                            ToolTip.text: t("Supprimer cette partie", "Remove this part")
                            onClicked: plugin.supprimer(index)
                        }
                    }
                }
            }
        }

        Label {
            visible: orphelines.count > 0
            text: t("Propriétés qui ne désignent plus aucun instrument (relevées par le dernier export) :",
                    "Properties that no longer match any instrument (found by the last export):")
            font.bold: true
        }
        Repeater {
            model: orphelines
            delegate: CheckBox {
                text: t("Supprimer « %1 » (%2)", "Delete \"%1\" (%2)").arg(nom).arg(valeur)
                checked: supprimer
                onToggled: orphelines.setProperty(index, "supprimer", checked)
            }
        }

        Label {
            visible: verifie
            text: alertesTess.length
                  ? t("Tessitures : %1 point(s) à vérifier", "Ranges: %1 point(s) to check").arg(alertesTess.length)
                  : t("✓ Tessitures : rien d'anormal (tessiture lue à droite, do3 = do central)",
                      "✓ Ranges: nothing unusual (written range on the right, C4 = middle C)")
            color: alertesTess.length ? "#b45309" : "#2a6f2a"
            font.bold: true
        }
        Repeater {
            model: alertesTess
            delegate: Label {
                text: "⚠ " + modelData
                color: "#b45309"
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
        }
        Repeater {
            model: zonesHautes
            delegate: Label {
                text: modelData + t("  (repères O+ / O- / O pour corriger)", "  (use O+ / O- / O markers to adjust)")
                color: "#1d4ed8"
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
        }

        Label {
            visible: alerte !== ""
            text: alerte
            color: "#b00020"
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
        }

        RowLayout {
            Layout.alignment: Qt.AlignRight
            spacing: 8
            Button {
                text: t("Vérifier les tessitures", "Check ranges")
                enabled: alerte === ""
                ToolTip.visible: hovered
                ToolTip.text: t("Enregistre la partition, puis fait les contrôles de la fenêtre d'Export global avec les parties saisies ici",
                                "Saves the score, then runs the Export global window's checks on the parts entered here")
                onClicked: verifierTessitures()
            }
            Item { Layout.preferredWidth: 20 }
            Button {
                text: t("Annuler", "Cancel")
                onClicked: quit()
            }
            Button {
                text: t("Enregistrer", "Save")
                enabled: alerte === ""
                highlighted: true
                onClicked: enregistrer()
            }
        }
    }
}
