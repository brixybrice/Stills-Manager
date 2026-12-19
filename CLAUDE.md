# Stills Manager — CLAUDE.md

## Architecture

Single-page Flask app. **Tout le code UI est dans `index.html`** (~4750 lignes). Pas de build step, pas de framework JS.

```
Stills-Manager/
├── server.py        # Flask backend — API + file-save endpoint
├── index.html       # HTML + CSS + JS (tout en un)
├── vendor/
│   ├── sortable.min.js
│   └── jspdf.umd.min.js
└── requirements.txt
```

Le serveur tourne sur `http://127.0.0.1:5001` (pas 5000 : AirPlay Receiver macOS y répond 403 ; surchargeable via la variable `STILLS_PORT`). Lancer avec `python server.py`.

---

## État global (JS)

```javascript
allImages   // filenames dans le dossier ouvert
selections  // { tabName: [filename, ...] }
selOrder    // ordre des onglets
activeSel   // onglet actif

lbImages / lbIdx / lbContext  // état du lightbox
lbMultiSel  // Set() de filenames pour le déplacement en groupe (lightbox)
lbCompareMode / lbCompareNameA  // mode A/B

clipsMetadata   // objet chargé depuis ._stills_metadata.json ou ._clips.json
folderName      // nom du dossier ouvert
mainView        // 'gallery' | 'report'

cumulMode       // boolean — mode over-selection (galerie des sélections agrégées)
allImagesBase   // liste non-triée (source de vérité avant sort)
sortMode        // 'none' | 'alpha' | 'scene' | 'date'
fileDates       // { relPath: mtime } chargé depuis /api/file-dates pour le tri Date
```

---

## Persistence

| Donnée | Stockage |
|--------|----------|
| Sélections | `.stills-selections.json` dans le dossier ouvert (auto-save 350ms) |
| Paramètres Contact Sheet | `localStorage` clé `stills-cs-settings` |
| Paramètres Color Palette | `localStorage` clé `stills-palette-settings` |
| Chemins d'export | `localStorage` clé `stills-paths` |
| Données production | `localStorage` clé `stills-production` |
| Options export modal | `localStorage` clé `stills-export-opts` |
| Thème | `localStorage` clé `stills-theme` |
| Titre / tri des rapports | `localStorage` clés `stills-report-names`, `stills-report-sort` |
| Préférences thumbs clips | `localStorage` clé `stills-thumb-prefs` |

---

## Fonctions clés par domaine

### Sélections / onglets
- `curSel()` — tableau de la sélection active
- `toggleInSel(name)` / `removeFromSel(name)` / `clearSel()`
- `addNewSel()` — crée un onglet en **dupliquant** la sélection courante
- `switchSel(name)` / `renameSel()` / `deleteSel()`
- `shuffleSel()` / `invertSel()` — randomise / inverse l'ordre de la sélection active (icônes header du panneau Selection)
- `divideByScene()` — groupe les images de la sélection active par `getImageScene()` et crée un nouvel onglet par scène (`Scene [Scene]`, dédupliqué via suffixe `(2)`, `(3)`… en cas de collision de nom ; scène manquante → `Scene Unknown`) ; sélection initiale intacte, icône header (à gauche de shuffle)
- `pushHistory()` / `undo()` / `redo()` — undo/redo complet

### Rendu
- `renderAll()` → `renderTabs()` + `renderGallery()` + `renderSelection()`
- `queueSave()` — debounce 350ms → POST `/api/selections`

### Sort & Cumul
- `setSortMode(mode)` — trie `allImages` à partir de `allImagesBase` ; clic sur le bouton actif désélectionne
- `getImageScene(filepath)` — `findMarkerForImage()` → `metadata.Scene` (voir « Lien still ↔ clip »)
- `enterCumulMode()` / `exitCumulMode()` / `toggleCumulMode()` — mode over-selection
- `updateCumulUI(folderCount, imageCount)` / `updateSortUI()` — mise à jour de l'UI des boutons

### Grille : multi-sélection, zoom, drag & drop
- `gridMulti` (Set) / `gridAnchor` / `gridCursor` — marquage **distinct** de la sélection active : surlignage ambre (`.thumb-wrap.multi`), jamais persisté. **Clic = ajouter/retirer de la sélection active** (`gridClickToggle`, le 2e clic d'un double-clic restaure sélection, ordre et historique) ; **Cmd/Ctrl+clic = marquer/démarquer** ; Shift+clic = étendre les marques depuis `gridAnchor` ; **double-clic = lightbox**. `toggleInSel` met la grille à jour sur place (`refreshGridSel()`), sans recharger les vignettes
- `gridNavKey(e)` — Maj+←/→ (±1) et Maj+↑/↓ (±nb de colonnes réel via `gridColCount()`, lu dans `getComputedStyle`) étendent `gridMulti` ; `refreshGridMulti()` ne touche que les classes (pas de re-render des vignettes). Entrée = `addGridMultiToSel()`, Échap = vider. Handler dans le keydown global, seulement si aucune modale/lightbox n'est ouverte et `mainView === 'gallery'`
- Zoom : boutons −/+ → `setGridCols(n)` écrase `--cols` en inline (prime sur les media queries), persisté `stills-grid-cols`
- Drag & drop : chaque `.thumb-wrap` est `draggable`, payload `GRID_DND_TYPE` (liste de noms : tout `gridMulti` si la vignette en fait partie, sinon la vignette seule) ; `#selList` gère `dragover`/`drop` (index d'insertion calculé au milieu des `.sel-item`, repère `.drop-before`/`.drop-end`)
- `body { user-select: none }` — réactivé uniquement sur input/textarea/select/contenteditable

### Lightbox
- `#lbSelPanel` — volet de sélection (droite), replié/déplié par `#lbSelToggle`, état `stills-lb-sel-open` ; `renderLbSelPanel()` appelé par `updateLb()` ; clic sur une ligne = naviguer vers cette image si elle est dans `lbImages`
- `openLightbox(images, idx, context)` / `closeLb()`
- `updateLb()` — met à jour tout l'UI du lightbox
- `renderCarousel()` — 7 slots (±3 autour de lbIdx) ; Shift+click → `lbMultiSel`
- `lbMoveGroup(dir)` — déplace le groupe lbMultiSel (ou l'image courante si vide) de ±1 position
- `syncLightboxToSel()` — resync lbImages/lbIdx après mutation externe

### Export
- `exportPDF()` — PDF stills, 16:9 paysage. Checkbox `pdfNoWm` ("No watermark", pied du pane PDF, persistée via `CS_SETTING_IDS`) : le bouton Export saute le dialogue batch watermark et exporte une seule fois avec `wmSuppress = true` (y compris le Contact Sheet ajouté). Le filigrane d'app (`drawAppFiligrane`) reste. N'affecte pas l'envoi email (qui appelle `exportPDF()` directement)
- `exportCS(fmt)` — Contact Sheet ('jpg'|'png'|'pdf')
- `exportEDL()` — DaVinci Resolve Markers EDL, sélection active uniquement
- `exportALE()` / `exportCSV()` — métadonnées clips
- `exportShootReport()` / `exportClipsReport()` / `exportQCReport()` — rapports PDF
- `exportPalette(fmt)` — Color Palette ('jpg'|'png'|'pdf') : bande de couleurs dominantes (3 par image, `extractDominantColors()`, fallback `avgColor()`) de la sélection active, ratio fixe 2.39:1. Rendu partagé preview/export via `paletteRender(canvas, W, H)`. Onglet `setTabPalette` dans la modale Export, chemin d'export partagé avec `contactSheet`. Ne dépend pas de `clipsMetadata`
- `exportPrint(fmt)` — Print ('jpg'|'png'|'pdf') : contact sheet prêt à imprimer, taille papier réelle (mm) + DPI réel, marges T/B/L/R en mm, crop global (ratio cible ou trim pixels T/B/L/R) appliqué à toutes les images avant mise en grille. Rendu partagé preview/export via `printRender(canvas, W, preloadedImgs, pageIndex, overrideH)`, grille calculée avec `csCalcGrid()` (réutilisé, aspect uniforme après crop). Pane `setPanePrint` dans la modale Export, chemin d'export dédié `print` (onglet Paths). Pas de titre/watermark/prod-info/color-band — volontairement minimal, contrairement à Contact Sheet

### Rapports (vue Clips Report + PDF Shoot / Clips / QC)
- `clipVal(clip, key)` — lecture d'un champ : `metadata`, puis `clip_properties` si absent **ou vide**. Ne pas relire les blocs à la main
- `isGoodTake(clip)` — seule façon de tester une prise cerclée. Resolve ≤ 20 écrit `Good Take` = `"1"`/`"0"` ; Resolve 21 en a fait un champ Tags (Good Take / Untagged / Rejected) et écrit `"true"`/`"false"`. Ne jamais comparer à `'1'`
- `reportShootDay(clips)` — "Shooting Day" = `Shoot Day` des clips, jamais le nom de timeline (ligne omise si vide)
- `reportTitleFor(clips, type)` — titre d'un PDF (`type` : shoot/clips/qc), un nom par rapport (`loadReportNames()` / `saveReportName()`, clé `stills-report-names`, reprise de l'ancien `stills-report-title` commun), pris en compte si son bouton « ✎ Custom » est actif (coloré) ; sinon ou vide = nom de timeline. Un seul champ ouvert à la fois (`toggleReportName()`). Tokens `[Timeline]` `[Report Type]` (type de rapport) `[Shoot Day]` `[Project]` `[Production]`, insérés au curseur par les boutons `.token-btn`. Un « / » tapé crée un sous-dossier dans le chemin d'export (`reportNameParts()`, `reportSave()`) et le titre du PDF est la dernière partie ; un « / » dans la valeur d'un token devient « - ». Sans chemin d'export (téléchargement), pas de dossier : avertissement dans la modale. `reportFileName()` : le fichier suit le titre, suffixe `_shoot_report`… omis si `[Report Type]` est utilisé ; ALE/CSV gardent le nom de timeline
- `getReportClips()` — liste filtrée + triée, source unique de la vue (`#reportToolbar`) et des 3 PDF. `reportFilter` (good/cam/scene/day/colors, remis à zéro via `noReportFilter()`) est remis à zéro à chaque ouverture de dossier, `reportSort` est persisté (`stills-report-sort`) ; la recherche compte comme un filtre. Bouton « American slating » (`reportSort.slating`, persisté, indépendant de celui du Merge Mode) : `reportSceneKey()` ramène la scène à son numéro (`_slateNum`) pour le filtre Scene, et le tri Scene groupe par numéro puis libellé. Tri Timecode : par Shoot Day d'abord. Second niveau (`reportSort.then`/`thenDesc`, persistés) : choix permis dans `REPORT_SORT_THEN` (masqué pour timeline/timecode/name, qui ordonnent déjà tout), ordre final = niveau 1 + niveau 2 + `REPORT_SORT_TAIL`. Filtre actif → mention « Filtered: … » dans le PDF et suffixe `_filtered`. ALE/CSV ignorent toujours les filtres ; le Shoot Report est agrégé, le tri n'y a pas d'effet

### Lien still ↔ clip (vignettes, rapports, EDL, tri par scène, légendes)
- **Source unique : `getMarkerLookup()`**, construit à partir des fichiers **réellement présents** (`clipsMetadata.stills`, ajouté par `/api/metadata`), jamais à partir de `exported_filename` seul : un JSON de timeline complète liste des marqueurs jamais exportés, et un nouvel export partiel réécrit le JSON en oubliant les stills précédentes. Ne jamais faire `imgUrl(marker.exported_filename)`
- Lien **exact** (still → marqueur) : nom enregistré (même dossier via `still_dir`, sinon dossier parent), ou nom du clip + source TC / frame timeline dans le nom de fichier
- Lien **inexact** (`inexact: true`) : seul le clip est connu (son nom est dans le nom de fichier) → métadonnées du clip, mais pas de timecode (EDL à `00:00:00:00`). Cas aussi du « skip grab », qui donne le même nom à tous les marqueurs d'un clip : lien exact seulement s'il y a autant de fichiers que de marqueurs
- `findMarkerForImage(path)` — still → marqueur ; `clipStills(clipName)` — stills présentes d'un clip ; `clipThumb(clipName)` — vignette à afficher (vue + PDF). `stills-thumb-prefs` stocke un nom de fichier (les anciens index numériques restent lus)
- Format EDL : `source 00:00:00:00 00:00:00:01 | record tcIn tcOut`

- Tri par scène : toujours `_sceneCmp()` (règles American slating : lettres ignorées si la scène a un chiffre, scènes sans chiffre en dernier) puis `_natCmp()`, y compris dans `csSortByScene()` / `csGetSceneGroups()`. Ne pas comparer avec `<`/`>` : `19` et `19A` n'y sont pas ordonnés

### Couleurs de marqueurs
- `marker_color` (nom Resolve : Blue, Red…) écrit par le script Resolve dans chaque entrée de `markers_metadata` ; absent des anciens JSON → pastilles masquées. `stillColor(path)`, `clipColors(clipName)`, `''` = « No color »
- Points sans texte (nom + nombre en info-bulle), communs aux deux vues, `renderColorChips()` : galerie (`galleryColors`, filtré dans `applySortToImages()`, à droite de « Inverse ») et Clips Report (`reportFilter.colors`). États indépendants, vidés à l'ouverture d'un dossier
- Galerie filtrée : `allImages` = stills **visibles**, `allImagesBase` = toutes. Select all / Inverse ne touchent que les visibles. La sélection active n'est jamais filtrée
- Report filtré : vignettes et détail via `reportStills()`, donc uniquement les stills des couleurs choisies (PDF compris)

### Dossier par onglet
- URL : `?path=…` + `&subfolders=1` si « Include subfolders » est coché (écrite par `loadFolder()`, relue au démarrage) — un rechargement rouvre le dossier dans le même mode
- Le serveur est partagé entre les onglets : chaque requête nomme le dossier de son onglet (`openedPath` → en-tête `X-Stills-Dir` dans `api()`, `?dir=` dans `imgUrl()`), lu par `request_folder()` côté serveur (seuls les dossiers passés par `/api/open` sont acceptés). Toute nouvelle route liée au dossier doit passer par `request_folder()`, pas par le `current_dir` global

### Export / Contact Sheet
- `initCsSettings()` — charge depuis localStorage au démarrage
- `saveCsSettings()` — appelé à chaque changement via `csChanged()`
- `CS_SETTING_IDS` — liste des IDs de champs CS à persister
- `pxPerPt` (calculé une fois en tête de `csRender`, réutilisé par Title/Footer/Caption) — conversion pt→px : mm/dpi réels pour A4/A3 (`(25.4/72) * (W/dims.a4.PW)`, comme `printTitleSize`), sinon convention écran 96dpi mise à l'échelle de `W` par rapport à une référence Full HD 1920 (`(W/1920)*(96/72)`). Purement proportionnel à `W`, donc l'aperçu live (rendu à 580px, une fraction de la largeur d'export réelle) reste WYSIWYG-fidèle à l'export plein DPI
  - **Bug corrigé** : Title/Footer/Caption flooraient leur taille en px à une valeur assez haute (8px pour Title à l'origine, 6px pour Caption) pour rester lisibles même dans le petit aperçu. Comme ce floor ne s'applique QUE côté aperçu (`W`=580 étant petit, la valeur brute tombe facilement sous le floor) et jamais côté export plein DPI (`W` grand, floor jamais atteint), il gonflait artificiellement le texte de l'aperçu par rapport à sa vraie taille exportée — surtout visible à faible taille en pt. Floor réduit à 2px partout (aligné sur `printTitleSize`, qui n'a jamais eu ce problème) : le texte peut devenir illisible dans un tout petit aperçu à faible pt, mais reste fidèle à ce que donnera l'export, ce qui est la priorité
  - **Même bug corrigé pour `csMargin`** ("Gap (px)") : contrairement à `csA4Margin`/`pxPerPt` (déjà proportionnels à `W`), le gap était appliqué en pixels bruts tels quels, donc identique en valeur absolue que le canvas fasse 580px (aperçu) ou 1920+px (export) — proportionnellement bien plus visible sur le petit aperçu. Fix : `margin = Math.round(csMarginRaw * W / dims.W)` — `dims.W` étant la largeur d'export réellement sélectionnée, ce facteur vaut exactement 1 à l'export (comportement export inchangé, aucune régression) et < 1 dans l'aperçu (rendu à une fraction de `dims.W`), donc le gap n'y paraît plus exagéré
- **Title** — en plus du champ texte + couleur existants : `csTitleSize` en points (défaut 14pt, même style d'input que Caption — flèches natives, pas de slider) et `csTitleAlign` (left/center/right, choisi via 3 boutons icônes `.align-btn` dans `#csTitleAlignGroup`, valeur miroir dans un `<input type=hidden id=csTitleAlign>` pour rester compatible avec la boucle générique `CS_SETTING_IDS`). `ctx.textAlign` natif gère l'ancrage du texte ; seul le pavé de fond (pill) doit être recalé manuellement selon l'alignement (`pillX` différent par cas). Titre toujours dessiné uniquement sur `pageIndex === 0`, comme avant
- **Footer** — nouveau, toggle `csFooterOn` (checkbox, révèle `#csFooterFields` via `updateCsFooterFieldsVis()`) : texte (`csFooterText`) + couleur (`csFooterColor`), taille en pt + position (`csFooterSize`/`csFooterAlign`, même dispositif de boutons icônes que Title via `#csFooterAlignGroup`/`csWireAlignGroup()`), fond couleur + opacité (`csFooterBgColor`/`csFooterBgOpacity`, même pattern slider que "Title background"). Menu délibérément identique à Title (même code de pill/pavé, dupliqué plutôt que factorisé — les deux sont assez courts et légèrement asymétriques verticalement pour que la factorisation n'apporte pas grand-chose). Réserve `footerH` en bas (symétrique de `titleH` en haut, soustrait de `availH`) donc n'empiète jamais sur la grille ; dessiné uniquement sur `pageIndex === 0` comme Title (pas de support tokens `[page]`/scène — non demandé, contrairement au Title de Print)
- `csWireAlignGroup(groupId, hiddenId)` / `csUpdateAlignBtns(groupId, hiddenId)` — fonctions partagées par les deux groupes de boutons position (Title et Footer) ; `csWireAlignGroup` attache les listeners une seule fois (pas dans `initCsSettings()`, qui elle est ré-appelable), `csUpdateAlignBtns` peut être rappelée sans risque pour resynchroniser la classe `.active` après un chargement localStorage
- `drawAppFiligrane(ctx, W, H, bgHex?)` — filigrane de marque fixe, non configurable par l'utilisateur : "exported by stills-manager - be4post.com", 12% d'opacité, taille minuscule (`Math.max(6, Math.round(W*0.005))`), horizontal, justifié à droite tout en bas de la page (`ctx.textAlign='right'`, ancré à `(W-padX, H-padY)` — `padX` garde un retrait horizontal lisible depuis le bord droit, `padY` volontairement minuscule (`Math.max(1, Math.round(fs*0.15))`) pour que le texte colle vraiment au bord bas plutôt que d'être visuellement "posé" au-dessus avec une marge notable), appliqué à **tous les exports rendus sur canvas** : Contact Sheet (`csRender`, fond `csBg`), Print (`printRender`, fond blanc fixe), Color Palette (`paletteRender`, fond `#101010`), Stills individuelles (`exportIndivStills`) et Stills PDF (`exportPDF`, par image) — ces deux derniers sans `bgHex` connu (contenu photo imprévisible) donc couleur blanche par défaut, comme le filigrane utilisateur existant (`csDrawWatermark`). Couleur choisie via `csTextColor(bgHex)` quand le fond est connu et uni, pour rester lisible aussi bien sur un fond clair (Print) que sombre (Palette). Volontairement **absent** des rapports PDF texte (Shoot/Clips/QC Report), qui ont leur propre pied de page (`Be4Post - X Report`) et ne sont pas rendus sur canvas
  - Toujours ancré au bord bas réel de la page, **y compris quand un Footer Contact Sheet est actif** — se superpose volontairement à celui-ci plutôt que d'être décalé au-dessus (choix explicite de l'utilisateur ; une version précédente le décalait de `footerH` pour éviter la collision, désormais abandonnée)
  - **N'apparaît jamais dans l'aperçu live**, seulement à l'export réel : `csRender`/`printRender`/`paletteRender` servent aux deux (aperçu à petite résolution dans `$('csCanvas')`/`$('printCanvas')`/`$('paletteCanvas')`, export dans un canvas fraîchement créé via `document.createElement('canvas')`) — plutôt que de faire transiter un paramètre `isExport` à travers tous les call sites, chaque fonction compare simplement `canvas !== $('csCanvas')` (etc.) juste avant d'appeler `drawAppFiligrane` : vrai uniquement pour un canvas d'export, jamais pour le canvas de preview persistant de la modale
- **Caption** — deux légendes indépendantes, activables séparément et pouvant coexister :
  - `csCaptionMeta`/`csCaptionMetaColor` — `Scene/Shot-TakeCamera` (ex. `12/3-2A`), résolue par `getStillCaption(filepath)` (composé de `getImageScene()` + `getMarkerField(filepath, keys)` pour Shot/Take/Camera — plusieurs alias de clé essayés dans `metadata` puis `clip_properties`, ex. `['Camera #','Camera','Camera Number']` — puisque le champ exact dépend de la configuration Resolve de l'utilisateur). Pas de `clipsMetadata` → légende vide, pas d'erreur (dégradation silencieuse, cohérent avec `Sort by scene`)
  - `csCaptionFile`/`csCaptionFileColor` — nom de fichier de la still (`getStillFilename(filepath)`, basename sans extension — l'extension n'apporte rien de lisible dans une légende imprimée)
  - Chaque légende a sa propre checkbox + pastille couleur (sans label, sur la même ligne que sa checkbox), mais **Position + Size + Distance sont partagés** par les deux (`#csCaptionFields`, visible si au moins une des deux checkboxes est cochée via `updateCsCaptionFieldsVis()`) : `csCaptionPos` (6 valeurs `{above,below}-{left,center,right}`, ex. `below-center`), `csCaptionSize` en **points** (défaut 14pt, `<input type=number step=0.1>` — pas de slider, flèches haut/bas natives, converti en px via `pxPerPt` : mm/dpi réels pour A4/A3 comme `printTitleSize`, sinon convention écran 96dpi mise à l'échelle de `W` par rapport à une référence Full HD 1920), `csCaptionGap` (px, défaut 4, distance entre le bord de l'image et la légende la plus proche)
  - Si les deux sont actives, elles s'empilent : Scene/Shot-Take/Cam toujours au plus près de l'image, Filename une ligne plus loin (`offset = captionGap + idx * captionLineH`, `idx` = 0 pour meta, 1 pour filename) — avec une seule active, comportement identique à avant (une seule ligne à `captionGap`)
  - **Important** : activer/désactiver une légende, ou changer taille/distance, ne modifie **jamais** la position ni la taille des images — le placement de chaque image (`ix`/`iy`/`w`/`h`, centré dans sa cellule selon l'aspect ratio) est calculé exactement comme si aucune légende n'était cochée, puis chaque ligne de légende est dessinée en **overlay** ancré sur ce rectangle image déjà figé (`iy - offset` en baseline `bottom` pour `above-*`, `iy + h + offset` en baseline `top` pour `below-*`). Alignement horizontal et largeur max du texte basés sur `ix`/`w` (bords de l'image réelle après letterboxing), pas sur la cellule — donc centré sous la photo, pas sous la case. Conséquence assumée : à distance/taille élevée, le texte peut déborder dans la gouttière (`csMargin`) voire chevaucher la rangée voisine plutôt que de redimensionner quoi que ce soit
  - **Ordre de dessin en 2 passes** : toutes les images sont dessinées d'abord (boucle qui collecte aussi les légendes à dessiner dans `captionDraws`), puis toutes les légendes sont dessinées ensuite, dans une passe séparée. Nécessaire à cause du point précédent — une légende qui déborde dans la rangée suivante serait sinon effacée par le `drawImage()` de l'image suivante dessinée juste après dans la même boucle (bug initial : légendes invisibles dès que gap+taille dépassait le `csMargin` entre deux rangées)
  - Le path source de chaque image chargée est retrouvé via `img._stillPath`, posé par `loadImgEl()` (dérivé de l'URL via `pathFromImgUrl()`) et propagé par `cropImgEl()` — évite de faire transiter un tableau de chemins en parallèle des éléments `<img>`/`<canvas>` déjà chargés à travers tous les call sites de `csRender`/preview/export

### Export / Color Palette
- Pane `setPanePalette`, listé comme "Color Palette" dans `#expListModal`, même niveau que Contact Sheet, Stills et Print
- `initPaletteSettings()` / `savePaletteSettings()` — `PALETTE_SETTING_IDS` (résolution d'export), clé localStorage `stills-palette-settings`
- `generatePalettePreview()` / `paletteQueuePreview()` — aperçu live (debounce 450ms), même pattern que `generateCSPreview()`

### Export / Print
- Pane `setPanePrint`, listé comme "Print" dans `#expListModal` (entre Color Palette et EDL Marker), taille `exp-lg`
- `printGetPageDims()` — résout le preset papier (`printPreset` : a4p/a4l/letterp/custom) + DPI (`printDpi`) en `{wmm, hmm, dpi, W, H}`
- `printGetCropRect(img)` — crop global (mode `printCropMode` : `aspect` = ratio cible centré, `pixels` = trim T/B/L/R en px source) appliqué identiquement à chaque image avant mise en grille — pas de pan par photo (hors scope, contrairement à l'outil de référence externe dont cette feature s'inspire)
- `printRender(canvas, W, preloadedImgs, pageIndex, overrideH, forcedImages, pageTitle)` — même schéma que `csRender`, y compris les 2 derniers params scene-override : `W` sert à la fois pour l'aperçu basse-résolution (fit-to-container via `printCalcPreviewDims()`) et l'export plein DPI ; marges/gap convertis mm→px via `W / dims.wmm`.
  - Colonnes ET rows fixés (ou grille 100% auto) → grille uniforme via `csCalcGrid()`, comme Contact Sheet.
  - Colonnes fixées + **Rows = Auto** (cas courant, ex. colonne unique) → chemin dédié : hauteur de ligne dérivée de l'aspect réel de la première image, lignes empilées au gap configuré puis bloc centré verticalement (`vOffset`). Si le contenu dépasse `availH`, tout est réduit uniformément (`rowGap`/hauteur de ligne) — jamais de chevauchement même avec beaucoup d'images
  - `printAlign` (left/center/right) ne joue que sur le positionnement horizontal dans la cellule
- `printCalcPreviewDims(dims)` — ajuste la taille de preview pour qu'elle tienne entièrement dans `.cs-preview-area` (mode contain), au lieu d'une largeur fixe qui débordait pour les presets portrait (A4/Letter)
- **Title** (`printTitle`/`printTitleColor`/`printTitleSize`/`printTitleBgColor`/`printTitleBgOpacity`) — pastille dessinée en haut à gauche (réutilise `hexToRgba()`/`ctxRoundRect()`), dessinée sur **chaque page** (pas seulement la première, contrairement à Contact Sheet) car le texte peut varier par page via les tokens `[page]`/`[pages]`. `printTitleSize` en **points** (unité traditionnelle, défaut 14pt, slider 6–72) plutôt qu'en % de la largeur de page (choix explicite de l'utilisateur) : converti en px via `titleSizePt * (25.4/72) * pxPerMm`, le même `pxPerMm` (= `W / dims.wmm`) que marges/gap — donc taille physique réelle constante sur le papier, cohérente entre aperçu basse-résolution et export plein DPI, peu importe le preset papier
  - Résolution du titre en 2 temps : `printResolveTitle(sceneValue)` remplace le token littéral `[Scene]` (appelé par les *callers* — `exportPrint`/`generatePrintPreview`/`navigatePrintPreview` — puisqu'eux seuls connaissent le groupe courant) ; puis `printRender` lui-même remplace `[page]`/`[pages]` une fois la pagination de CE rendu connue (page courante / nombre total de pages **dans le groupe scène courant**, pas dans tout l'export). `[Scene]` est un token à taper manuellement dans `printTitle` (pas de checkbox dédiée ni d'auto-insertion — le hint sous le champ Title liste les tokens disponibles)
- `printSortScene` ("Sort by scene", placé juste après le bloc Title, avant Columns) — **regroupe par scène, une page (ou plus) par scène**, comme Contact Sheet : `csGetSceneGroups()` (réutilisée telle quelle) donne `[{scene, images}]` ; `exportPrint`/`generatePrintPreview` itèrent les groupes et appellent `printRender(..., forcedImages, printResolveTitle(group.scene))` par groupe, avec pagination interne si un groupe dépasse une page. Sans `clipsMetadata`, retombe silencieusement sur l'export standard (non groupé)
  - Navigation preview en mode scène : `generatePrintPreview()` précharge toutes les images de tous les groupes puis fait un rendu à blanc (`scratch` canvas) de chaque groupe pour connaître son `totalPages` réel, et construit `printPreviewFlat` — une entrée par **page rendue** (pas une entrée par scène) — pour que `navigatePrintPreview()` parcoure bien toutes les pages de toutes les scènes, y compris une scène qui déborde sur plusieurs pages (au lieu de rester bloqué sur sa page 1). `printPageLabel()` affiche alors `Scene X (pY/Z) — n/total`. Contact Sheet a la même limitation non corrigée (`csPreviewGroups`, une entrée par scène) — si on corrige un jour, dupliquer ce pattern côté `generateCSPreview`/`navigateCSPreview`
- Fond de page **volontairement non configurable, toujours blanc** (`#ffffff` en dur dans `printRender`) — décision explicite de l'utilisateur, ne pas réintroduire un champ `printBg`. Pas de watermark, info prod ni bande couleur (contrairement à Contact Sheet)
- `initPrintSettings()` / `savePrintSettings()` — `PRINT_SETTING_IDS` (gère les checkboxes via `el.type === 'checkbox'`, comme `CS_SETTING_IDS`), clé localStorage `stills-print-settings`
- Chemin d'export dédié `path_print` (onglet Paths, `PATH_IDS`)
- `.cs-settings` du pane Print élargi à 340px en inline style (au lieu des 260px par défaut de la classe) pour que les labels de marges ("Margin top/bottom/left/right (mm)") ne soient pas coupés. Le pane Contact Sheet reprend la même largeur 340px (même inline style) pour que les deux panes soient visuellement alignés

### Export / Email (envoi Gmail)
- **Authentification** : API Gmail + OAuth « Desktop app », scope `gmail.send` (+ `userinfo.email` pour afficher le compte). Secrets **hors projet** dans `~/.stills-manager/mail/` (`client_secret.json`, `token.json`, `account.json`, `recipients.json`, `mail-log.jsonl`, fichiers en 0600). Dépendances Google importées en lazy côté serveur (`_mail_libs()`), statut `libs:false` si absentes → `pip install -r requirements.txt`
- **Routes `server.py`** : `/api/mail/status`, `/client-secret`, `/auth` (flux OAuth local, bloquant jusqu'au consentement), `/disconnect`, `/send` (un destinataire par appel, pièces jointes base64 `attachments:[{filename,data}]`, limite ~24 Mo), `/recipients` GET/POST (validation des adresses). Toutes passent par `_mail_guard()` : refuse tout `Host`/`Origin` ≠ `127.0.0.1|localhost:PORT` (un site tiers ne peut pas déclencher un envoi). En-têtes injectés (`\n`) → 400
- **Settings** (`#wmModal`) : onglet **Email** (`openMail()`, connexion + défauts objet/corps/pause/taille max, clé `stills-mail-defaults`) et onglet **Recipients** (`openRecipients()`, liste `{name,email,enabled,watermark,closedSet}` enregistrée côté serveur dans `recipients.json`, import/export JSON). Défauts à l'ajout : watermark coché, closed set décoché
- **Envoi** : entrée « Send by Email » de `#expListModal` (pane `setPaneMail`, `initMailPane()`). `runMailSend(recipients, isTest)` : confirmation listant chaque destinataire (nb de stills, watermark, closed set), puis par destinataire `buildMailPdfs(r, type)` qui force `excludeClosedSet = !r.closedSet`, `wmBatch`/`wmSuppress` selon `r.watermark` et active `mailCapture` — `pdfSave()` stocke alors le PDF en mémoire au lieu de l'écrire — avant d'appeler le vrai `exportPDF()` / `exportCS('pdf')` / `exportPrint('pdf')` (type choisi à chaque envoi). État restauré en `finally`. Pause entre envois, bouton Stop, rapport ✓/✗ par destinataire. « Send test to me » envoie le vrai PDF à soi seul. Le format Print n'a pas de filigrane (comportement propre à Print)
- `csDrawWatermark()` respecte `wmSuppress` (filigrane coupé pour un destinataire sans WM)

### Live Mode (crop sensor)
- `getLiveCropDims()` / `getLiveTransform()` / `cropImgEl()`
- `loadImgForExport(url)` — charge + applique le crop pour l'export

---

## Métadonnées clips (._stills_metadata.json)

```json
{
  "timeline": "20260504_D34",
  "frame_rate": 24.0,
  "markers_metadata": {
    "87042": {
      "timeline_frame": 87042,
      "timeline_tc": "01:00:26:18",
      "clip_name": "A207C001_260504K9.mxf",
      "source_tc": "09:50:24:02",
      "exported_filename": null,
      "metadata": { ... },
      "clip_properties": { ... }
    }
  }
}
```

Généré par le script DaVinci Resolve **DaVinci-Resolve-Stills-Markers**.

---

## Conventions importantes

- **Pas de build** — éditer `index.html` directement.
- `$(id)` est un alias de `document.getElementById`.
- `imgUrl(p)` construit l'URL `/api/image/{path}`.
- `pushHistory()` **avant** toute mutation de `selections` pour que undo/redo fonctionne.
- Un seul bouton `#mainExportBtn` ("Export") dans `#selFooter` (panneau droit) ouvre la modale liste des exports (`openExpList()`).
- Trois modales distinctes, à ne pas confondre :
  - `#wmModal` ("Settings", `Cmd+;`) — réglages généraux : Production, Watermark, Paths, Live Mode (`openWm()`/`openProd()`/`openPaths()`, `closeWm()`, `switchSettingsTab()`).
  - `#expListModal` — modale liste intermédiaire : PDF, Stills, Contact Sheet, Color Palette, EDL Marker, chacun cliquable (`openExpList()`/`closeExpList()`). Cliquer une ligne appelle `openExportDetail(tab)`.
  - `#mainExportModal` — modale de détail **sans onglets**, n'affiche que le pane de l'export choisi (`EXPORT_PANES`), avec un bouton retour (`expBackBtn` → `backToExpList()`) vers la liste et un titre dynamique (`EXPORT_TITLES`). Sa taille (classe `.exp-sm` / `.exp-md` / `.exp-lg` sur `#expDetailBox`, définie par `EXPORT_SIZES`) s'adapte au contenu du pane : compacte pour PDF/EDL (texte + bouton), moyenne pour Stills (formulaire), large pour Contact Sheet/Color Palette (réglages + preview live). `closeMainExport()` ferme tout (détail + liste).
  - `#exportModal` (Clips Report, `Cmd+E`) — reste inchangée : Shoot Report, Clips Report, QC Report, ALE, CSV (`openExportModal()`/`closeExportModal()`/`runExports()`). **Attention aux noms de fonctions proches mais distincts** : `openExportDetail`/`closeMainExport` (nouvelle modale Export) vs `openExportModal`/`closeExportModal` (Clips Report).
- Le bouton `+` d'onglet appelle `addNewSel()` qui duplique la sélection courante.

---

## Utilisateur

Film/DIT professionnel, francophone. Utilise DaVinci Resolve. Nommage clips : `A207C001_260504K9.mxf` (convention ARRI/Sony). Timecodes au format `HH:MM:SS:FF`.

## Version actuelle : v1.6.1
