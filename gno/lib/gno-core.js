/* gnō- core: the narrative language, its converters, the Player pipeline,
   the image catalogs and the package decoders. Plain functions and
   constants, no Vue and no app state; shared by the editor
   (authoring/index.html) and the standalone player (player/index.html).
   A classic script: its top-level declarations are globals the pages
   use directly. Needs marked, JSZip and js-yaml loaded before it is used. */

// v2: a JSON bundle (source + graph layout + presentation setup), replacing
// v1's bare narrative text. Deliberately a new prefix rather than sniffing
// the stored value's shape — old saves are left untouched under their old
// key, not silently reinterpreted; see the migration note in gno/README.md.
const STORAGE_PREFIX = 'gno-narrative-v2:';

/* ── LANGUAGE VERSIONS AND CONVERTERS ──
   A narrative package — the .gno text, the graph layout, the presentation
   setup and its scenario SVGs — is written in one version of the gnō
   language, recorded only in its manifest (`manifest.json` in a zip, the
   `manifest` field of a browser save or of the autosave draft), never in
   the YAML or SVG files. The editor and the Player understand only the
   latest version, GNO_VERSION. Anything older is brought up to date when
   it is opened, by chaining the converters below, and the author is told
   what changed. A package with no manifest is version 1.

   The protocol for changing the language is in gno/CLAUDE.md. In short:
   while a version is under development, every change that alters how a
   package is written or read updates that version's converter (the last one
   in CONVERTERS); a converter of a finished version is never changed again.
   Each converter carries its own copies of the patterns it needs, so later
   changes to the parser can't change what it does. */
const GNO_VERSION = '1.1';          // the version this editor reads and writes (under development)
const GNO_FIRST_VERSION = '1';      // assumed for a package without a manifest
const MANIFEST_FILE = 'manifest.json';

// "1" < "1.1" < "1.2" < "2": compared part by part, numerically.
function compareVersions(a, b) {
  const pa = String(a).split('.').map(Number), pb = String(b).split('.').map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d) return Math.sign(d);
  }
  return 0;
}

function makeManifest(files) {
  return { format: 'gno', version: GNO_VERSION, ...(files || {}) };
}

// The version a manifest declares; no manifest (or no version in it) is the
// first version.
function manifestVersion(manifest) {
  return manifest && typeof manifest === 'object' && manifest.version != null
    ? String(manifest.version)
    : GNO_FIRST_VERSION;
}

// Version 1 -> 1.1: language symbols instead of English words, and the
// subscene (see README, "Versions").
//   - "(Start)" / "(End)" after a scene heading become "(*)" / "(**)";
//   - an entity leaving, "@guard ->", becomes "@guard =>", since "->" after an
//     entity now starts a divert;
//   - in the scenario designs, every text area's id gets the "_text" suffix,
//     and an anchor saved with only a `label` gets it as its id (the anchor
//     written without an id in an SVG file is the `files` stage's, below).
// Entity options (indented choices under a standalone entity line) and their
// `<entity>.action_N` items are new in 1.1: what version 1 read as text or as
// plain items is listed to check.
// Lines that version 1 read one way and 1.1 reads another, but that can't be
// rewritten to keep their old meaning, are listed for the author to check.
function convert_1_to_1_1(bundle) {
  const notes = [];
  const ID = "@[\\p{L}\\p{N}_'-]+";
  const REF = `${ID}(?:\\s*\\+\\s*${ID})*`;
  const HEADING = /^(#{1,6}\s+.+?\s*:\s*.+?\s*)\(\s*(start|end)\s*\)(\s*)$/i;
  const EXIT = new RegExp(`^(\\s*${REF})(\\s+)->(\\s*)$`, 'u');
  const NOW_EXIT = new RegExp(`^${REF}\\s+=>$`, 'u');
  const NOW_DIVERT = new RegExp(`^${REF}(?:\\s+[^\\s:@]+)*?\\s+(?:->|~>)\\s*\\S`, 'u');
  const DIALOG = new RegExp(`^--\\s*${REF}`, 'u');
  const ENTITY_LINE = new RegExp(`^(${REF})(?:\\s+[^\\s:@]+)*$`, 'u');
  const OPTION = /^(?:\t| {2,})[ \t]*\*\s+.+?\s*(?:->|=>|~>)\s*\S/;
  let markers = 0, exits = 0;
  const check = [];
  let inDialog = false; // a dialog's text runs from its "-- @who" cue to a blank line
  let optionsOwner = null; // the entity of the standalone line the lines right after are under
  const lines = String(bundle.source || '').split('\n').map((line, i) => {
    const t = line.trim();
    const owner = optionsOwner;
    optionsOwner = null;
    // an indented choice right under a standalone entity line was text in
    // version 1 (a nested list item); in 1.1 it is an option of that entity
    if (owner && !inDialog && OPTION.test(line)) {
      check.push(`line ${i + 1}: "${t}" was text; it is now an option of ${owner}.`);
      optionsOwner = owner;
      return line;
    }
    const hm = line.match(HEADING);
    if (hm) {
      markers++;
      inDialog = false;
      return `${hm[1]}(${hm[2].toLowerCase() === 'start' ? '*' : '**'})${hm[3]}`;
    }
    if (t === '') { inDialog = false; return line; }
    if (DIALOG.test(t)) { inDialog = true; return line; }
    if (inDialog) return line;
    if (t.startsWith('*')) {
      if (/^\*\s+.+?~>\s*\S/.test(t) && !/->/.test(t)) check.push(`line ${i + 1}: "${t}" was plain text; it is now a choice opening a subscene.`);
      return line;
    }
    const em = line.match(EXIT);
    if (em) { exits++; return `${em[1]}${em[2]}=>${em[3]}`; }
    if (NOW_EXIT.test(t)) check.push(`line ${i + 1}: "${t}" gave the entity the state "=>"; it now makes the entity leave.`);
    else if (NOW_DIVERT.test(t)) check.push(`line ${i + 1}: "${t}" gave the entity state words; it is now an entity divert.`);
    else {
      const lm = t.match(ENTITY_LINE);
      if (lm) optionsOwner = lm[1].replace(/\s+/g, ' ');
    }
    return line;
  });
  if (markers) notes.push(`${markers} start/end marker(s) rewritten: (Start) → (*), (End) → (**).`);
  if (exits) notes.push(`${exits} entity exit(s) rewritten: "@entity ->" → "@entity =>".`);
  // Scenario designs. Version 1 text areas could be named without the "_text"
  // suffix ("speech", "text_1", "action_N_label"); in 1.1 every text area's
  // id carries it, so each gets it (the "_label" dropped first), followed
  // through the lists of the stacks and groups holding it. Anchors of older
  // browser saves had no svgId, only a `label`; it becomes their id.
  const renamedTexts = [];
  let namedAnchors = 0;
  const designs = {};
  Object.entries((bundle.presentation && bundle.presentation.scenario_designs) || {}).forEach(([name, d]) => {
    if (!d || typeof d !== 'object' || !Array.isArray(d.items)) { designs[name] = d; return; }
    const items = d.items.map(it => (it && typeof it === 'object' ? { ...it } : it));
    items.forEach(it => {
      if (it && it.kind === 'anchor' && !it.svgId && it.label) {
        it.svgId = String(it.label);
        delete it.label;
        namedAnchors++;
      }
    });
    const used = new Set(items.map(it => it && it.svgId));
    items.forEach(it => {
      if (!it || it.kind !== 'text') return;
      const old = String(it.svgId || '');
      if (old.endsWith('_text')) return;
      const base = old.replace(/_label$/, '');
      let id = base + '_text', n = 1;
      while (used.has(id)) id = `${base}_${n++}_text`;
      items.forEach(c => {
        if (c && (c.kind === 'layout' || c.kind === 'group') && Array.isArray(c.children)) {
          c.children = c.children.map(cid => (cid === old ? id : cid));
        }
      });
      used.add(id);
      it.svgId = id;
      renamedTexts.push(`${old} → ${id}`);
    });
    designs[name] = { ...d, items };
  });
  if (renamedTexts.length) notes.push(`${renamedTexts.length} text area ID(s) given the "_text" suffix: ${renamedTexts.join(', ')}.`);
  if (namedAnchors) notes.push(`${namedAnchors} anchor(s) of an older save named after their label.`);
  Object.entries(designs).forEach(([name, d]) => {
    ((d && d.items) || []).forEach(it => {
      const id = String((it && it.svgId) || '').replace(/_text$/, '').toLowerCase();
      if (id === 'subscene' || id.startsWith('subscene.')) {
        check.push(`scenario "${name}": the item "${id}" now marks where subscenes open.`);
      } else if (/^.+\.action_\d+$/.test(id)) {
        check.push(`scenario "${name}": the item "${id}" now shows an option of the entity "${id.replace(/\.action_\d+$/, '')}".`);
      }
    });
  });
  check.forEach(c => notes.push('Check ' + c));
  const presentation = bundle.presentation && bundle.presentation.scenario_designs
    ? { ...bundle.presentation, scenario_designs: designs }
    : bundle.presentation;
  return { bundle: { ...bundle, source: lines.join('\n'), presentation }, notes };
}

// Version 1 -> 1.1, on a zip's raw files: the 1.1 reader names an anchor by
// its `id` alone, while version 1 fell back to its data-gno-anchor marker
// when the `<g>` had no id. Such an anchor gets the marker as its id.
function convert_1_to_1_1_files(files) {
  const ANCHOR_TAG = /<g\b[^>]*\sdata-gno-anchor\s*=\s*("[^"]*"|'[^']*')[^>]*>/g;
  const HAS_ID = /\sid\s*=/;
  let anchors = 0;
  const out = {};
  Object.entries(files).forEach(([path, text]) => {
    if (typeof text !== 'string' || !/\.svg$/i.test(path)) { out[path] = text; return; }
    out[path] = text.replace(ANCHOR_TAG, (tag, marker) => {
      if (HAS_ID.test(tag)) return tag;
      anchors++;
      return tag.replace(/^<g\b/, `<g id=${marker}`);
    });
  });
  const notes = anchors ? [`${anchors} anchor(s) without an id named after their data-gno-anchor marker.`] : [];
  return { files: out, notes };
}

// The converters, in order. Each takes a package from `from` to `to`:
//   bundle(bundle) -> { bundle, notes } — on the decoded package { source,
//     layout, presentation: { image_libraries, entities, extra_entities,
//     player, scenario_designs } }, the shape every way of opening a narrative
//     arrives at; this is where changes of meaning are converted;
//   files(files) -> { files, notes } — optional, on a zip's raw files
//     ({ path: text }), run before they are decoded; only for a version that
//     changes how something is written in the files, so the current reader
//     can read them. Browser saves hold the decoded package, so a change of
//     meaning always belongs in `bundle`, which must then also accept data
//     a `files` stage already brought up to date.
const CONVERTERS = [
  { from: '1', to: '1.1', bundle: convert_1_to_1_1, files: convert_1_to_1_1_files },
];

// The chain of converters from `version` to GNO_VERSION, or an error when
// there is none (a version newer than this editor, or an unknown one).
function converterChain(version) {
  const chain = [];
  let v = String(version);
  while (compareVersions(v, GNO_VERSION) < 0) {
    const step = CONVERTERS.find(c => compareVersions(c.from, v) === 0);
    if (!step) return { chain, error: `No converter from version ${v} of the gnō language.` };
    chain.push(step);
    v = step.to;
  }
  if (compareVersions(v, GNO_VERSION) > 0) {
    return { chain, error: `This narrative is in version ${v} of the gnō language, newer than this editor's (${GNO_VERSION}). It was opened as is and may not show correctly.` };
  }
  return { chain, error: null };
}

// Runs the `files` stages of the chain on a zip's raw files.
function upgradeFiles(files, version) {
  const { chain } = converterChain(version);
  const notes = [];
  chain.forEach(step => {
    if (!step.files) return;
    const r = step.files(files);
    files = r.files;
    notes.push(...r.notes);
  });
  return { files, notes };
}

// Brings a decoded package up to GNO_VERSION. Returns { bundle, report },
// report being null when nothing was done, else { from, to, notes, error }
// for the author.
function upgradeBundle(bundle, version, fileNotes = []) {
  const { chain, error } = converterChain(version);
  const notes = [...fileNotes];
  chain.forEach(step => {
    const r = step.bundle(bundle);
    bundle = r.bundle;
    notes.push(...r.notes);
  });
  const report = chain.length || error ? { from: String(version), to: GNO_VERSION, notes, error } : null;
  return { bundle, report };
}

/* ── GNO PARSER ── */
// Scene heading: "# Title: Scenario" with an optional trailing "(*)" / "(**)"
// marker used by the Player to find where the narrative begins and ends —
// symbols, so a narrative in any language reads the same.
const SCENE_RE = /^(#{1,6})\s+(.+?)\s*:\s*(.+?)\s*(?:\(\s*(\*\*?)\s*\))?\s*$/;

// The marker group of a SCENE_RE match -> 'start' | 'end' | null.
function sceneMarker(raw) {
  if (!raw) return null;
  return raw === '*' ? 'start' : 'end';
}

// A choice: "* Label -> Target" goes to Target; "* Label ~> Target" opens
// Target as a subscene over the current scene.
const DIVERT_RE = /^\*\s+(.+?)\s*(->|~>)\s*(.+)$/;
const SUBSCENE_ARROW = '~>';

// An entity option: a choice indented (two spaces or more, or a tab) on the
// lines right after a standalone entity line, offered by that entity while it
// is on stage instead of at the scene's end. Besides "->" and "~>", an option
// can use "=>": it goes to Target and takes the entity along, on stage from
// the target's start. Groups: 1 the label, 2 the arrow, 3 the target.
const OPTION_RE = /^(?:\t| {2,})[ \t]*\*\s+(.+?)\s*(->|=>|~>)\s*(\S.*)$/;
const CARRY_ARROW = '=>';

function optionFromMatch(m) {
  return { label: m[1].trim(), target: m[3].trim(), overlay: m[2] === SUBSCENE_ARROW, carry: m[2] === CARRY_ARROW };
}

// Every divert leaving a scene — its choices, its entity diverts
// (`@door -> Target`), then its entity options — as the Graph draws them.
function sceneDiverts(scene) {
  return [...scene.diverts, ...(scene.entityDiverts || []), ...(scene.entityOptions || [])];
}

function parseGno(source) {
  // Returns: { scenes: [{id, title, scenario, marker, body, lineStart,
  //   diverts: [{label, target, overlay}],          — the "* Label -> Target" choices
  //   entityDiverts: [{label, target, overlay, entityId}] — "@door -> Target" lines
  //   entityOptions: [{label, target, overlay, carry, entityId, entity}] }]
  //     — "  * Label -> Target" lines under a standalone entity line
  // `overlay` is true for a subscene ("~>"), `carry` for an option taking its
  // entity along ("=>"). Choices, entity diverts and entity options are kept
  // apart because `action_N` numbers the choices only.
  const lines = source.split('\n');
  const scenes = [];
  let current = null;
  let inDialog = false; // lines after a "-- @who:" cue, up to a blank line, are its text
  let optionsOwner = null; // the entity whose standalone line the current option lines are under

  lines.forEach((line, idx) => {
    const sm = line.match(SCENE_RE);
    if (sm) {
      if (current) scenes.push(current);
      const title = sm[2].trim();
      const scenario = sm[3].trim();
      const marker = sceneMarker(sm[4]);
      const id = slugify(title + '-' + scenario + '-' + idx);
      current = { id, title, scenario, marker, body: [], diverts: [], entityDiverts: [], entityOptions: [], lineStart: idx };
      inDialog = false;
      optionsOwner = null;
      return;
    }
    if (current) {
      const trimmed = line.trim();
      const om = optionsOwner && line.match(OPTION_RE);
      if (om) {
        current.entityOptions.push({ ...optionFromMatch(om), entityId: optionsOwner.entityId, entity: optionsOwner.written });
        current.body.push(line);
        return;
      }
      optionsOwner = null;
      const dm = line.match(DIVERT_RE);
      if (dm) {
        current.diverts.push({ label: dm[1].trim(), target: dm[3].trim(), overlay: dm[2] === SUBSCENE_ARROW });
      } else if (trimmed === '') {
        inDialog = false;
      } else if (/^--\s*@/.test(trimmed)) {
        inDialog = true;
      } else if (!inDialog) {
        const em = trimmed.match(ENTITY_DIVERT_RE);
        if (em) {
          const ref = parseEntityRef(em[1]);
          current.entityDiverts.push({ label: ref.written, target: em[4].trim(), overlay: em[3] === SUBSCENE_ARROW, entityId: ref.entityId });
        } else {
          const lm = trimmed.match(ENTITY_LINE_RE);
          if (lm && !isExitState(lm[2] || '')) optionsOwner = parseEntityRef(lm[1]);
        }
      }
      current.body.push(line);
    }
  });
  if (current) scenes.push(current);
  return scenes;
}

function slugify(s) {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
}

/* ── ENTITY PARSER ── */
// Several entities joined with "+" ("@king + @queen") act together as a group:
// one occurrence whose entityId is the group's key and whose `members` lists
// the entities in it. The key sorts the members, so "@queen + @king" names
// the same group, and it is also how Presentation stores the group's images.
const ENTITY_ID_SRC = "@[\\p{L}\\p{N}_'-]+";
const ENTITY_REF_SRC = `${ENTITY_ID_SRC}(?:\\s*\\+\\s*${ENTITY_ID_SRC})*`;

// A standalone entity line that diverts: "@door -> The Garden", optionally
// with state words before the arrow ("@door left open ~> The Map"). While the
// entity is on stage, clicking it takes the divert. The arrow needs a space
// before it, since "-" may be part of an id.
// Groups: 1 the entity (or group), 2 its state words, 3 the arrow, 4 the target.
const ENTITY_DIVERT_RE = new RegExp(`^(${ENTITY_REF_SRC})((?:\\s+[^\\s:@]+)*?)\\s+(->|~>)\\s*(\\S.*)$`, 'u');

// A standalone entity line: "@prince right sad" (the whole line, optional
// state words). Unless it is an exit, the option lines right after it
// (OPTION_RE) are its entity's options.
// Groups: 1 the entity (or group), 2 its state words.
const ENTITY_LINE_RE = new RegExp(`^(${ENTITY_REF_SRC})((?:\\s+[^\\s:@]+)*)$`, 'u');

// "@guard =>": the entity leaves the scene.
const isExitState = state => String(state).trim() === '=>';

function entityGroupKey(members) {
  const unique = [...new Set(members)];
  unique.sort((a, b) => idKey(a).localeCompare(idKey(b)));
  return unique.join(' + ');
}

// The members of a reference in the order they were written, without repeats
// ("@queen +@king" -> "@queen + @king"). Groups are resolved by their key, but
// shown the way the author wrote them.
function entityWrittenRef(members) {
  return [...new Set(members)].join(' + ');
}

// "@queen + @king" -> { entityId: '@king + @queen', members: ['@king', '@queen'],
// written: '@queen + @king' }; a single entity (or one repeated) has no members.
function parseEntityRef(text) {
  const ids = text.split('+').map(t => t.trim()).filter(Boolean);
  const key = entityGroupKey(ids);
  const written = entityWrittenRef(ids);
  return key.includes(' + ') ? { entityId: key, members: key.split(' + '), written } : { entityId: key, members: null, written };
}

// Detects @entity mentions in three forms:
//  1. standalone: "@prince right sad"  (whole line, optional state words)
//  2. dialog: "-- @king left happy: Hello!" or "-- @king:\n...\n..." (state, then dialog until a blank line)
//  3. inline: "@king" appearing anywhere inside ordinary prose (no state captured)
// Each form also takes a group ("@king + @queen left").
function analyzeEntities(source) {
  const lines = source.split('\n');
  const occurrences = [];
  const entityIndex = new Map(); // id -> { states: string[], occurrenceIdx: number[] }

  const SCENE_RE  = /^#{1,6}\s+(.+?)\s*:\s*(.+)$/;
  const DIALOG_RE = /^--\s*(.+)$/;
  // \p{L}/\p{N} (Unicode letter/number) instead of \w so accented identifiers
  // (e.g. "@príncipe") are recognized in full, not just their ASCII prefix.
  const FORM1_RE  = ENTITY_LINE_RE;
  const ID_RE     = new RegExp(`^${ENTITY_REF_SRC}`, 'u');
  const INLINE_RE = new RegExp(ENTITY_REF_SRC, 'gu');

  let currentScene = null;

  // A group's occurrence is listed under the group and under each member.
  function register(refText, type, extra) {
    const n = occurrences.length;
    const { entityId, members, written } = parseEntityRef(refText);
    const occ = Object.assign({ n, entityId, members, written, type, state: '', divert: null, options: null, dialogLines: [], context: '', scene: currentScene }, extra);
    occurrences.push(occ);
    [entityId, ...(members || [])].forEach(id => {
      if (!entityIndex.has(id)) entityIndex.set(id, { states: [], occurrenceIdx: [] });
      const data = entityIndex.get(id);
      data.occurrenceIdx.push(n);
      if (occ.state && !data.states.includes(occ.state)) data.states.push(occ.state);
    });
    return occ;
  }

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    const trimmed = raw.trim();
    if (trimmed === '') continue;

    const sm = trimmed.match(SCENE_RE);
    if (sm) { currentScene = sm[1].trim(); continue; }

    if (trimmed.startsWith('*')) continue;

    const dm = trimmed.match(DIALOG_RE);
    if (dm) {
      const header = dm[1];
      const colonIdx = header.indexOf(':');
      const headPart = (colonIdx >= 0 ? header.slice(0, colonIdx) : header).trim();
      const idMatch = headPart.match(ID_RE);
      if (idMatch) {
        const state = headPart.slice(idMatch[0].length).trim();
        const sameLine = colonIdx >= 0 ? header.slice(colonIdx + 1).trim() : '';
        const dialogLines = sameLine ? [sameLine] : [];
        let j = i + 1;
        // stop at a blank line, or at another dialog cue that immediately follows with no separator
        while (j < lines.length && lines[j].trim() !== '' && !DIALOG_RE.test(lines[j].trim())) { dialogLines.push(lines[j].trim()); j++; }
        register(idMatch[0], 'dialog', { state, dialogLines, lineStart: i, lineEnd: j - 1 });
        i = j - 1;
      }
      continue;
    }

    const em = trimmed.match(ENTITY_DIVERT_RE);
    if (em) {
      const divert = { target: em[4].trim(), overlay: em[3] === SUBSCENE_ARROW };
      register(em[1], 'state', { state: (em[2] || '').trim(), divert, lineStart: i, lineEnd: i });
      continue;
    }

    const wm = trimmed.match(FORM1_RE);
    if (wm) {
      // the option lines right under it are its options; a new block
      // replaces the entity's earlier options (see buildScenePlayback)
      const state = (wm[2] || '').trim();
      const options = [];
      let j = i + 1, om;
      if (!isExitState(state)) {
        while (j < lines.length && (om = lines[j].match(OPTION_RE))) { options.push(optionFromMatch(om)); j++; }
      }
      register(wm[1], 'state', { state, options: options.length ? options : null, lineStart: i, lineEnd: j - 1 });
      i = j - 1;
      continue;
    }

    let m;
    INLINE_RE.lastIndex = 0;
    while ((m = INLINE_RE.exec(raw))) {
      register(m[0], 'mention', { context: trimmed, lineStart: i, lineEnd: i, matchIndex: m.index, matchText: m[0] });
    }
  }

  return { occurrences, entityIndex };
}

/* ── MARKDOWN RENDERER ── */
// The arrow a divert is shown with: a plain arrow for "->", the
// picture-in-picture icon for a subscene ("~>"), a walking figure for an
// option taking its entity along ("=>").
function divertIconHtml(overlay, carry) {
  if (overlay) return '<i class="ti ti-picture-in-picture" title="Subscene"></i>';
  return carry ? '<i class="ti ti-walk" title="The entity goes along"></i> →' : '→';
}

// The options of an entity line, as the preview lists them under it.
function entityOptionsHtml(options, titleToId) {
  const rows = options.map(o => {
    const targetId = titleToId[o.target.toLowerCase()];
    return `<div class="divert-line"><span class="divert-label">${escH(o.label)}</span>`
      + `<a class="divert-arrow" href="${targetId ? '#' + escH(targetId) : '#'}">${divertIconHtml(o.overlay, o.carry)} ${escH(o.target)}</a></div>`;
  });
  return `<div class="entity-options">${rows.join('')}</div>`;
}

function entityBlockHtml(occ) {
  const parts = [`<span class="pill-entity">${escH(occ.written || occ.entityId)}</span>`];
  if (occ.state) parts.push(`<span class="state-chip">${escH(occ.state)}</span>`);
  if (occ.divert) parts.push(`<span class="entity-divert">${divertIconHtml(occ.divert.overlay)} ${escH(occ.divert.target)}</span>`);
  if (occ.type === 'dialog') parts.push(`<span class="dialog-text">${escH(occ.dialogLines.join(' '))}</span>`);
  const cls = occ.type === 'dialog' ? 'dialog-line' : 'entity-line';
  return `<div class="${cls}" id="entity-occ-${occ.n}">${parts.join('')}</div>`;
}

// Wraps each @id inline mention in a span, leaving surrounding markdown untouched
// so marked.js still processes emphasis/links/etc. in the rest of the line.
function substituteMentions(rawLine, mentionOccs) {
  let result = '';
  let cursor = 0;
  mentionOccs.forEach(occ => {
    result += rawLine.slice(cursor, occ.matchIndex);
    result += `<span class="pill-entity-inline" id="entity-occ-${occ.n}">${escH(occ.matchText)}</span>`;
    cursor = occ.matchIndex + occ.matchText.length;
  });
  result += rawLine.slice(cursor);
  return result;
}

function renderGno(source, scenes, entities) {
  // Build a map of title -> scene id for preview anchors
  const titleToId = {};
  scenes.forEach(s => {
    titleToId[s.title.toLowerCase()] = s.id;
  });

  const blockByLine = new Map();    // lineStart -> entity 'dialog'/'state' occurrence
  const mentionsByLine = new Map(); // lineIndex -> inline 'mention' occurrences, in order
  entities.occurrences.forEach(occ => {
    if (occ.type === 'mention') {
      if (!mentionsByLine.has(occ.lineStart)) mentionsByLine.set(occ.lineStart, []);
      mentionsByLine.get(occ.lineStart).push(occ);
    } else {
      blockByLine.set(occ.lineStart, occ);
    }
  });

  // Pre-process: replace scene headings, divert lines, and entity forms
  const lines = source.split('\n');
  const out = [];

  let sceneIdx = 0;

  for (let idx = 0; idx < lines.length; idx++) {
    const line = lines[idx];

    const sm = line.match(SCENE_RE);
    if (sm) {
      const title = sm[2].trim();
      const scenario = sm[3].trim();
      const marker = sceneMarker(sm[4]);
      const id = scenes[sceneIdx] ? scenes[sceneIdx].id : slugify(title + scenario);
      sceneIdx++;
      out.push('');
      out.push(`<div class="scene-heading-block" id="${escH(id)}">`);
      out.push(`<span class="scene-label">Scene${marker ? ` <span class="scene-marker-badge">${escH(marker)}</span>` : ''}</span>`);
      out.push(`<span class="scene-title">${escH(title)}</span>`);
      out.push(`<span class="scene-scenario">Scenario: ${escH(scenario)}</span>`);
      out.push(`</div>`);
      out.push('');
      continue;
    }
    const dm = line.match(DIVERT_RE);
    if (dm) {
      const label = dm[1].trim();
      const target = dm[3].trim();
      const targetId = titleToId[target.toLowerCase()];
      const href = targetId ? `#${targetId}` : '#';
      out.push('');
      out.push(`<div class="divert-line">`);
      out.push(`<span class="divert-label">${escH(label)}</span>`);
      out.push(`<a class="divert-arrow" href="${href}">${divertIconHtml(dm[2] === SUBSCENE_ARROW)} ${escH(target)}</a>`);
      out.push(`</div>`);
      out.push('');
      continue;
    }
    if (blockByLine.has(idx)) {
      const occ = blockByLine.get(idx);
      out.push('');
      out.push(entityBlockHtml(occ));
      if (occ.options) out.push(entityOptionsHtml(occ.options, titleToId));
      out.push('');
      idx = occ.lineEnd;
      continue;
    }
    if (mentionsByLine.has(idx)) {
      out.push(substituteMentions(line, mentionsByLine.get(idx)));
      continue;
    }
    out.push(line);
  }

  return marked.parse(out.join('\n'), { gfm: true, breaks: false });
}

function escH(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// True if every non-blank line from fromIdx..toIdx is a divert line — i.e.
// nothing but the scene's choice list follows a given point.
function restIsOnlyDiverts(lines, fromIdx, toIdx) {
  for (let i = fromIdx; i <= toIdx; i++) {
    const t = lines[i].trim();
    if (t === '') continue;
    if (DIVERT_RE.test(t)) continue;
    return false;
  }
  return true;
}

/* ── PLAYER: splits a scene's body into pause-delimited "beats" ── */
// A new beat starts after:
//   - a lone "--" line (the line itself is dropped, not shown), or
//   - the last line of a dialog (or an unbroken run of dialog lines) —
//     *unless* nothing but the scene's diverts follow it, since presenting
//     the diverts is already a wait and doesn't need a pause of its own.
// Everything else (prose, state lines, inline mentions) just accumulates into
// the current beat. The final beat — whatever is left when the scene body
// ends — is shown together with the scene's diverts / end screen.
//
// Alongside each beat, this also tracks which entities are "on stage": an
// entity becomes present the moment it's first mentioned (any form) and stays
// present — carrying its most recently given state — until either the scene
// ends or a standalone "@entity =>" line (state text of exactly "=>") marks
// it as having exited.
//
// An entity given a divert ("@door -> Target", "@door ~> Target") keeps it
// while it stays on stage; `entityDiverts` lists, per beat, the diverts of the
// entities on stage as { label, target, overlay, entityId }.
//
// Likewise an entity given options (the "  * Label -> Target" lines under its
// standalone line) keeps them while on stage; `entityOptions` lists them per
// beat as { entityId, written, options: [{ label, target, overlay, carry, n,
// entityId, entity }] }. An entity has either a divert or options: the
// latest line giving one replaces both, so a second options block replaces
// the first.
//
// `carried` lists entities brought in by an option with "=>" from the scene
// before, as `stages` gave them there: they are on stage from the first beat,
// with the states they had. `stages` gives, per beat, every entity on stage
// as { entityId, members, written, states } — the states given to it since
// it entered, in order — which is what an "=>" option takes along.
//
// For the graphic Player, each beat additionally carries:
//   - events: the entity mentions made in that beat, in order, as
//     { entityId, labels, exit, divert } — the raw material `foldStageFrames` replays;
//   - speech: what is spoken/narrated in that beat, in source order, as
//     { kind: 'free', html } (prose outside any dialog) or
//     { kind: 'dialog', entityId, html } — routed to text areas by
//     `routeSpeech`.
function buildScenePlayback(scene, bodyEnd, source, entities, carried = []) {
  const lines = source.split('\n');
  const bodyStart = scene.lineStart + 1;

  const blockByLine = new Map();    // lineStart -> dialog/state occurrence
  const mentionsByLine = new Map(); // lineIndex -> inline mention occurrences
  entities.occurrences.forEach(occ => {
    if (occ.lineStart < bodyStart || occ.lineStart > bodyEnd) return;
    if (occ.type === 'mention') {
      if (!mentionsByLine.has(occ.lineStart)) mentionsByLine.set(occ.lineStart, []);
      mentionsByLine.get(occ.lineStart).push(occ);
    } else {
      blockByLine.set(occ.lineStart, occ);
    }
  });

  const beats = [];
  const rosters = [];
  const events = [];
  const speeches = [];
  const entityDiverts = [];
  const entityOptions = [];
  const stages = [];
  let current = [];
  let currentEvents = [];
  let currentSpeech = [];
  let freeLines = []; // raw prose lines since the last dialog / beat boundary
  const roster = new Map(); // entityId -> latest known state ('' = present, no known state)
  const activeDiverts = new Map(); // entityId -> its divert, while on stage
  const activeOptions = new Map(); // entityId -> its options, while on stage
  const stage = new Map(); // entityId -> { entityId, members, written, states }, while on stage

  // The text roster lists a group's members one by one, in the order written;
  // the graphic Player gets the group as a whole (`members`), since it may
  // have its own image.
  function applyEntityOccurrence(occ) {
    const ids = occ.members ? occ.written.split(' + ') : [occ.entityId];
    if (occ.type === 'state' && !occ.divert && isExitState(occ.state)) {
      ids.forEach(id => roster.delete(id));
      [occ.entityId, ...(occ.members || [])].forEach(id => {
        activeDiverts.delete(id);
        activeOptions.delete(id);
        stage.delete(id);
      });
      currentEvents.push({ entityId: occ.entityId, members: occ.members, labels: [], exit: true, divert: null, options: null });
      return;
    }
    ids.forEach(id => {
      if (occ.state) roster.set(id, occ.state);
      else if (!roster.has(id)) roster.set(id, '');
    });
    if (!stage.has(occ.entityId)) stage.set(occ.entityId, { entityId: occ.entityId, members: occ.members, written: occ.written || occ.entityId, states: [] });
    if (occ.state) stage.get(occ.entityId).states.push(occ.state);
    const divert = occ.divert ? { label: occ.written || occ.entityId, target: occ.divert.target, overlay: occ.divert.overlay, entityId: occ.entityId } : null;
    const options = occ.options
      ? occ.options.map((o, i) => ({ ...o, n: i + 1, entityId: occ.entityId, entity: occ.written || occ.entityId }))
      : null;
    if (divert || options) {
      activeDiverts.delete(occ.entityId);
      activeOptions.delete(occ.entityId);
    }
    if (divert) activeDiverts.set(occ.entityId, divert);
    if (options) activeOptions.set(occ.entityId, { entityId: occ.entityId, written: occ.written || occ.entityId, options });
    currentEvents.push({ entityId: occ.entityId, members: occ.members, labels: occ.state.split(/\s+/).filter(Boolean), exit: false, divert, options });
  }

  // Entities taken along from the scene before ("=>") enter first, replaying
  // the states they were given there, so they keep their image and, where
  // this scenario has the same anchor, their place.
  (carried || []).forEach(c => {
    const states = c.states && c.states.length ? c.states : [''];
    states.forEach(state => applyEntityOccurrence({ type: 'state', entityId: c.entityId, members: c.members || null, written: c.written, state, divert: null, options: null }));
  });

  // Prose becomes one speech item per uninterrupted run, so its position
  // relative to the dialogs around it survives (they may share a text area).
  function flushFree() {
    const md = freeLines.join('\n').trim();
    if (md) currentSpeech.push({ kind: 'free', html: marked.parse(md, { gfm: true, breaks: false }).trim() });
    freeLines = [];
  }

  function flushBeat() {
    flushFree();
    beats.push(current);
    rosters.push([...roster.entries()].map(([id, state]) => ({ id, state })));
    events.push(currentEvents);
    speeches.push(currentSpeech);
    entityDiverts.push([...activeDiverts.values()]);
    entityOptions.push([...activeOptions.values()]);
    stages.push(new Map([...stage].map(([id, e]) => [id, { ...e, states: [...e.states] }])));
    current = [];
    currentEvents = [];
    currentSpeech = [];
  }

  for (let idx = bodyStart; idx <= bodyEnd; idx++) {
    const line = lines[idx];
    const trimmed = line.trim();

    if (trimmed === '--') { flushBeat(); continue; }
    if (DIVERT_RE.test(trimmed)) continue; // diverts are presented separately, not as beat content

    if (blockByLine.has(idx)) {
      const occ = blockByLine.get(idx);
      current.push('', entityBlockHtml(occ), '');
      applyEntityOccurrence(occ);
      if (occ.type === 'dialog') {
        flushFree();
        currentSpeech.push({ kind: 'dialog', entityId: occ.entityId, members: occ.members, written: occ.written, html: marked.parseInline(occ.dialogLines.join(' ')).trim() });
      } else {
        freeLines.push(''); // a standalone entity line still separates the prose around it
      }
      idx = occ.lineEnd;
      if (occ.type === 'dialog') {
        const nextIsDialog = blockByLine.has(idx + 1) && blockByLine.get(idx + 1).type === 'dialog';
        if (!nextIsDialog && !restIsOnlyDiverts(lines, idx + 1, bodyEnd)) { flushBeat(); }
      }
      continue;
    }
    if (mentionsByLine.has(idx)) {
      const occs = mentionsByLine.get(idx);
      occs.forEach(applyEntityOccurrence);
      current.push(substituteMentions(line, occs));
      freeLines.push(line.replace(MENTION_RE, (_, id) => entityDisplayName(id)));
      continue;
    }
    current.push(line);
    freeLines.push(line);
  }
  flushBeat();

  return {
    beatsHtml: beats.map(ls => marked.parse(ls.join('\n'), { gfm: true, breaks: false }).trim()),
    rosters,
    events,
    speeches,
    entityDiverts,
    entityOptions,
    stages,
  };
}

/* ── PLAYER (graphic): what goes where on the scenario SVG ── */
// The graphic Player replays a scene on the scenario's designed SVG instead of
// printing it: entities appear at anchors, speech fills text areas, and a few
// specially-named items act as buttons. Everything below is pure — it turns a
// scene's playback, the entity/image associations and a scenario design into
// a flat list of layers to draw — so it can be reasoned about (and tested)
// without the Vue app.
const MENTION_RE = /@([\p{L}\p{N}_'-]+)/gu;

// "Dra_Sandra" -> "Dra Sandra": how an entity id (or group) reads in prose or
// as a speaker.
function entityDisplayName(id) {
  return String(id).replace(/@/g, '').replace(/_/g, ' ');
}

// Labels, anchor IDs and text-area IDs are all typed by hand in different
// places, so they are compared case- and accent-insensitively.
function idKey(s) {
  return String(s).normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

// Index in `tokens` where `phrase` occurs as a contiguous run, or -1.
function findPhrase(tokens, phrase) {
  for (let i = 0; i + phrase.length <= tokens.length; i++) {
    if (phrase.every((w, k) => tokens[i + k] === w)) return i;
  }
  return -1;
}

// Chooses which of an entity's images fits the labels written after it: the
// association sharing the most labels wins (a label may be several words, and
// must then appear as such), and on a tie the first one defined. When no label
// matches (or none was written) the entity's unlabeled image stands in as its
// default, else the first one defined. `used` holds the indices of the
// entity's labels the winner accounted for as state, so whatever is left can
// be read as an anchor name. Returns null without images.
function pickEntityImage(assocs, labels) {
  const tokens = labels.map(idKey);
  let best = null;
  assocs.forEach(assoc => {
    let score = 0;
    const used = new Set();
    assoc.labels.forEach(l => {
      const phrase = l.trim().split(/\s+/).filter(Boolean).map(idKey);
      const at = phrase.length ? findPhrase(tokens, phrase) : -1;
      if (at < 0) return;
      score++;
      phrase.forEach((_, k) => used.add(at + k));
    });
    if (!best || score > best.score) best = { assoc, score, used };
  });
  if (best && best.score === 0) {
    const plain = assocs.find(a => !a.labels.some(l => l.trim()));
    if (plain) best.assoc = plain;
  }
  return best;
}

// Replays a scene's entity events beat by beat and returns, for each beat, who
// is on stage: [{ entityId, members, assoc, anchorId, divert, options }] in
// order of entry. A divert or options, once given, stay with the entity until
// it leaves or is given new ones. An
// entity's labels are read as a state first (its image) and, of what remains,
// the first one naming an anchor of the SVG says where it stands. A later
// mention that says nothing about one of the two keeps what it had —
// `@king left` after `@king sad` moves the king without cheering him up.
//
// A group ("@king + @queen") with images of its own enters as one entry and,
// while on stage, hides its members' own images; it starts where its first
// member already stands unless it names an anchor. Leaving as a group takes
// the members along. A group without images is just its members, each
// mentioned with the same labels.
//
// A member mentioned alone (`-- @king: …`, `@king left`, `@king ->`) splits
// the group: every member goes back on stage on its own (see splitGroupsOf),
// and then the mention applies to its entity as usual — so members mentioned
// alone take their own labels, and the others stay as the group left them.
function foldStageFrames(eventsByBeat, associations, anchorKeys) {
  const onStage = new Map();

  // Breaks up every group on stage that has `id` as a member. Each member
  // stays (until it leaves explicitly), with the image best matching the
  // labels the group was last given (pickEntityImage: those labels, else
  // its image without labels, else its first one), where it stood before the
  // group formed, or else where the group stands.
  function splitGroupsOf(id) {
    [...onStage.entries()].forEach(([key, g]) => {
      if (!g.members || !g.members.includes(id)) return;
      onStage.delete(key);
      g.members.forEach(m => {
        const own = onStage.get(m);
        const pick = pickEntityImage(associations[m] || [], g.labels);
        onStage.delete(m); // re-entered, so it is drawn in the order of the split
        onStage.set(m, {
          entityId: m,
          members: null,
          assoc: pick ? pick.assoc : (own ? own.assoc : null),
          anchorId: (own && own.anchorId) || g.anchorId,
          labels: g.labels,
          divert: own ? own.divert : null,
          options: own ? own.options : null,
        });
      });
    });
  }

  function apply(ev) {
    const members = ev.members || null;
    if (!members) splitGroupsOf(ev.entityId);
    if (ev.exit) {
      onStage.delete(ev.entityId);
      if (members) members.forEach(m => onStage.delete(m));
      return;
    }
    const prev = onStage.get(ev.entityId) || { entityId: ev.entityId, members, assoc: null, anchorId: null, labels: [], divert: null, options: null };
    const pick = pickEntityImage(associations[ev.entityId] || [], ev.labels);
    const restate = !!pick && (pick.score > 0 || !prev.assoc);
    const rest = ev.labels.filter((_, i) => !(restate && pick.used.has(i)));
    const anchorKey = rest.map(idKey).find(k => anchorKeys.has(k));
    let anchorId = anchorKey ? anchorKeys.get(anchorKey) : prev.anchorId;
    if (!anchorId && members) {
      const placed = members.map(m => onStage.get(m)).find(e => e && e.anchorId);
      anchorId = placed ? placed.anchorId : null;
    }
    onStage.set(ev.entityId, {
      entityId: ev.entityId,
      members,
      assoc: restate ? pick.assoc : prev.assoc,
      anchorId,
      labels: restate ? ev.labels : prev.labels, // the labels its image was picked by
      // a divert or options replace both; a line giving neither keeps them
      divert: ev.divert || ev.options ? ev.divert : prev.divert,
      options: ev.divert || ev.options ? ev.options : prev.options,
    });
  }

  return eventsByBeat.map(events => {
    events.forEach(ev => {
      if (ev.members && !(associations[ev.entityId] || []).length) {
        ev.members.forEach(m => apply({ entityId: m, labels: ev.labels, exit: ev.exit, divert: ev.divert, options: ev.options }));
      } else {
        apply(ev);
      }
    });
    const grouped = new Set();
    onStage.forEach(e => (e.members || []).forEach(m => grouped.add(m)));
    return [...onStage.values()].filter(e => !grouped.has(e.entityId));
  });
}

// Text areas and the other items have separate IDs: while authoring, a text
// area and an entity can both be called `action_1` or `speech` — a pair that
// plays one role together. Behind the scenes (in the design data and the SVG)
// a text area's id always carries the `_text` suffix, so every svgId stays
// unique: `action_1` + `action_1_text`, `speech` + `speech_text`.
const TEXT_ID_SUFFIX = '_text';

// The ID an item is authored by: a text area's svgId without its suffix.
function itemRoleId(item) {
  return item.kind === 'text' && item.svgId.endsWith(TEXT_ID_SUFFIX)
    ? item.svgId.slice(0, -TEXT_ID_SUFFIX.length)
    : item.svgId;
}

// The svgId a typed ID stands for. For a text area, a suffix typed out
// (`action_1_text`, or the former `action_1_label`) is dropped first, since
// the suffix is the system's to add.
function roleSvgId(kind, id) {
  return kind === 'text' ? id.replace(/_(?:text|label)$/, '') + TEXT_ID_SUFFIX : id;
}

// Which special role, if any, a scenario item plays — the same for both items
// of a pair. `action_proceed` / `action_regress` / `action_N` are buttons; the
// text area of `action_N` carries the label of choice N. `<entity>.action_N`
// (`Lucinda.action_1`: the entity's name without "@") is the Nth option of
// that entity, shown while its options are open.
function actionRole(item) {
  if (item.kind !== 'entity' && item.kind !== 'text') return null;
  const key = idKey(itemRoleId(item));
  if (key === 'action_proceed') return { kind: 'proceed' };
  if (key === 'action_regress') return { kind: 'regress' };
  const m = /^action_(\d+)$/.exec(key);
  if (m) return { kind: 'choice', n: parseInt(m[1], 10) };
  const om = /^(.+)\.action_(\d+)$/.exec(key);
  if (om) return { kind: 'option', owner: om[1], n: parseInt(om[2], 10) };
  return null;
}

// The name an entity's options are shown by in a design (`<owner>.action_N`),
// compared as idKey: the entity without "@", or for a group its first member
// as written ("@Lucinda + @Jacinto" -> "lucinda"), as group speech falls
// back to its first member's area.
function optionOwnerKey(written) {
  return idKey(String(written).split('+')[0].trim().replace(/^@/, ''));
}

// Which of the graphic controls a design actually provides, so the Player can
// fall back to its plain buttons for the ones it lacks (a design without
// `action_proceed` would otherwise leave nothing to click). `options` holds
// "<owner>.action_N" keys.
function scenarioActionSlots(design) {
  const slots = { proceed: false, regress: false, choices: new Set(), options: new Set() };
  design.items.forEach(item => {
    const role = actionRole(item);
    if (!role) return;
    if (role.kind === 'choice') slots.choices.add(role.n);
    else if (role.kind === 'option') slots.options.add(role.owner + '.action_' + role.n);
    else slots[role.kind] = true;
  });
  return slots;
}

// `speech`, `_.speech`, `king.speech`: the text area shows the speech; an
// entity of the same ID (a speech bubble) shows only while it has some.
const isSpeechRole = item => (item.kind === 'text' || item.kind === 'entity') && /(^|\.)speech$/.test(idKey(itemRoleId(item)));
const isSpeechArea = item => item.kind === 'text' && isSpeechRole(item);

// Sends each piece of a beat's speech to a text area: prose to `_.speech`,
// a character's dialog to `<entity>.speech`, either falling back to `speech`.
// A group's dialog goes to `speech`, else to the first member's own area.
// Where several pieces share an area they stay in source order, and an area
// that isn't the speaker's own names the speaker.
// Speech with no area to go to isn't shown. Returns Map(svgId -> html).
function routeSpeech(items, design) {
  const areas = new Map(design.items.filter(isSpeechArea).map(it => [idKey(itemRoleId(it)), it.svgId]));
  const out = new Map();
  items.forEach(it => {
    let key, html;
    if (it.kind === 'free') {
      key = ['_.speech', 'speech'].find(k => areas.has(k));
      html = it.html;
    } else {
      const ownKey = id => idKey(id.replace(/^@/, '')) + '.speech';
      if (it.members) {
        key = areas.has('speech') ? 'speech' : it.members.map(ownKey).find(k => areas.has(k));
      } else {
        const own = ownKey(it.entityId);
        key = areas.has(own) ? own : (areas.has('speech') ? 'speech' : undefined);
      }
      const named = !!it.members || key === 'speech';
      html = `<p>${named ? `<strong class="speaker">${escH(entityDisplayName(it.written || it.entityId))}:</strong> ` : ''}${it.html}</p>`;
    }
    if (key === undefined) return;
    const id = areas.get(key);
    out.set(id, (out.get(id) || '') + html);
  });
  return out;
}

// Layouts are stacks in the manner of a CSS flexbox: a box, a direction
// (`column` stacks top to bottom, `row` left to right), and an ordered list of
// child item ids — which may be layouts or groups themselves. Children keep
// their own size; the layout decides where they go: `justify` places the run
// along the direction (start / center / end / space-between), `align` places
// each child across it (start / center / end), `gap` separates neighbours.
// Hidden children take no room, so the rest close up — speech stacked above
// the choices slides down when the choices aren't on offer. A layout with no
// visible child is itself hidden (unless `keepEmpty`, as while designing).
//
// Groups (`kind: 'group'`) hold their children where they were put, relative
// to the group's box: when the group is placed somewhere else (by a stack),
// its children move along. A group is shown while any of its children that
// can be hidden is (a speech area, a choice, a control, an anchor, a stack…);
// plain entity images — a speech bubble behind a speech area — don't keep it
// on screen, but go away with it. A group of plain images only is always shown.
//
// Returns { boxes: Map(svgId -> { x, y, w, h }) of top-left boxes for every
// item, hidden: Set(svgId) of the items inside a hidden group }.
const LAYOUT_JUSTIFY = ['start', 'center', 'end', 'space-between'];
const LAYOUT_ALIGN = ['start', 'center', 'end'];

function isContainer(item) {
  return item.kind === 'layout' || item.kind === 'group';
}

function itemBox(item) {
  return item.kind === 'anchor'
    ? { x: item.x - item.w / 2, y: item.y - item.h / 2, w: item.w, h: item.h }
    : { x: item.x, y: item.y, w: item.w, h: item.h };
}

// An entity image that never hides on its own (not a control, a choice, a
// speech bubble or a subscene frame).
function isDecorItem(item) {
  return item.kind === 'entity' && !actionRole(item) && !isSpeechRole(item) && !isSubsceneRole(item);
}

/* ── Subscene placement ──
   A subscene ("~>") is drawn over the scene it opens from. Where it goes is
   up to that scene's design: an item with the ID `subscene.<scenario>` (the
   subscene's scenario, spaces written as "_", compared ignoring case and
   accents) or, for any subscene, plain `subscene`, gives the box it is fitted
   into. A text area or an anchor is an invisible box; an entity image with
   the same ID is a frame shown only while that subscene is open. Without
   such an item the subscene is centered at its own size. */
const SUBSCENE_ID = 'subscene';

// `subscene.<scenario>` as an ID can hold it: no spaces.
function subsceneRoleKey(scenario) {
  return SUBSCENE_ID + '.' + idKey(scenario).trim().replace(/\s+/g, '_');
}

function isSubsceneRole(item) {
  if (item.kind !== 'entity' && item.kind !== 'text' && item.kind !== 'anchor') return false;
  const key = idKey(itemRoleId(item));
  return key === SUBSCENE_ID || key.startsWith(SUBSCENE_ID + '.');
}

// The items of `design` that place a subscene of `scenario`: those named for
// it, else those named plain `subscene`. A box (text area, anchor) comes
// before an entity image, which may be a larger frame around it.
function subscenePlaceholders(design, scenario) {
  const items = design.items.filter(isSubsceneRole);
  const own = subsceneRoleKey(scenario);
  let list = items.filter(it => idKey(itemRoleId(it)) === own);
  if (!list.length) list = items.filter(it => idKey(itemRoleId(it)) === SUBSCENE_ID);
  return list.sort((a, b) => (a.kind === 'entity') - (b.kind === 'entity'));
}

// Where a subscene goes over a frame of size W×H, in that frame's units:
// { x, y, w, h, scale } — w×h being the subscene's own size before `scale`.
// Into `box` when the frame names one (fitted, keeping its proportion,
// centered), else centered at its own size, scaled down if it doesn't fit. A
// subscene with no design is a text card filling the box.
function subsceneBox(design, W, H, box) {
  if (design) {
    const w = design.width, h = design.height;
    const scale = box ? Math.min(box.w / w, box.h / h) : Math.min(1, W / w, H / h);
    const area = box || { x: 0, y: 0, w: W, h: H };
    return { x: area.x + (area.w - w * scale) / 2, y: area.y + (area.h - h * scale) / 2, w, h, scale };
  }
  if (box) return { ...box, scale: 1 };
  const w = Math.min(W * 0.8, 640), h = H * 0.7;
  return { x: (W - w) / 2, y: (H - h) / 2, w, h, scale: 1 };
}

function layoutBoxes(design, isVisible, keepEmpty = false) {
  const byId = new Map(design.items.map(it => [it.svgId, it]));
  const boxes = new Map(design.items.map(it => [it.svgId, itemBox(it)]));
  const containers = design.items.filter(isContainer);
  const nested = new Set(containers.flatMap(c => c.children));
  const kidsOf = c => c.children.map(id => byId.get(id)).filter(it => it && it !== c);
  const visible = new Map();
  const placed = new Set();

  function vis(item, path = new Set()) {
    if (visible.has(item.svgId)) return visible.get(item.svgId);
    let v;
    if (!isContainer(item)) v = !!isVisible(item);
    else if (path.has(item.svgId)) return false; // a cycle from a hand-edited file
    else {
      path.add(item.svgId);
      const kids = kidsOf(item);
      const content = item.kind === 'group' ? kids.filter(k => !isDecorItem(k)) : kids;
      v = keepEmpty || (content.length ? content : kids).some(k => vis(k, path));
    }
    visible.set(item.svgId, v);
    return v;
  }

  // `box` is where the container ends up; its children follow from it.
  function place(container) {
    if (placed.has(container.svgId)) return;
    placed.add(container.svgId);
    const box = boxes.get(container.svgId);
    if (container.kind === 'group') {
      const own = itemBox(container);
      const dx = box.x - own.x, dy = box.y - own.y;
      kidsOf(container).forEach(k => {
        const b = itemBox(k);
        boxes.set(k.svgId, { ...b, x: b.x + dx, y: b.y + dy });
        if (isContainer(k)) place(k);
      });
      return;
    }
    // main axis: position/size along the direction; cross: across it
    const [P, S, Q, T] = container.direction === 'row' ? ['x', 'w', 'y', 'h'] : ['y', 'h', 'x', 'w'];
    const kids = kidsOf(container).filter(it => vis(it));
    const sizes = kids.map(k => boxes.get(k.svgId));
    const free = box[S] - sizes.reduce((sum, b) => sum + b[S], 0) - container.gap * Math.max(0, kids.length - 1);
    let at = box[P], gap = container.gap;
    if (container.justify === 'center') at += free / 2;
    else if (container.justify === 'end') at += free;
    else if (container.justify === 'space-between' && kids.length > 1 && free > 0) gap += free / (kids.length - 1);
    kids.forEach((k, i) => {
      const b = sizes[i];
      let cross = box[Q];
      if (container.align === 'center') cross += (box[T] - b[T]) / 2;
      else if (container.align === 'end') cross += box[T] - b[T];
      boxes.set(k.svgId, { ...b, [P]: Math.round(at), [Q]: Math.round(cross) });
      at += b[S] + gap;
      if (isContainer(k)) place(k);
    });
  }

  containers.filter(c => !nested.has(c.svgId)).forEach(place);

  // Everything inside a hidden group goes with it.
  const hidden = new Set();
  function hideAll(container, seen = new Set()) {
    if (seen.has(container.svgId)) return;
    seen.add(container.svgId);
    kidsOf(container).forEach(k => { hidden.add(k.svgId); if (isContainer(k)) hideAll(k, seen); });
  }
  containers.filter(c => c.kind === 'group' && !vis(c)).forEach(c => hideAll(c));
  return { boxes, hidden };
}

// Draws one moment of a scene onto a scenario design, as layers in the
// design's own z-order. An entity image is drawn where its anchor sits, so it
// stacks like the anchor does. `ctx`:
//   frame    [{ entityId, anchorId, url, divert, options }] — who is on stage now
//   speech   Map(svgId -> html) from routeSpeech
//   diverts  [{ label, target, overlay }] — offered choices, once `atMenu`
//   canProceed / canRegress / atMenu — which controls are live right now
//   subscene the scenario of a subscene open over this frame, or null
//   openOptions { entityId, owner, options } — the entity whose options the
//            reader opened (clicking or hovering it), or null
// Returns { layers, subsceneBox } — `subsceneBox` being where that subscene
// goes (see subsceneBox), or null when the design names no place for it.
// A layer is { key, type: 'image'|'text', x, y, w, h, ... } with `click`
// ({ type: 'proceed'|'regress' }, { type: 'divert', divert } or
// { type: 'options', entityId, options }) when it is a button: a control, a
// choice, an entity carrying a divert or options, or one of those options
// (which also has `option: true`).
// What is shown is settled first, so the layouts can close up around what
// isn't before anything gets a position.
function buildPlayerStage(design, ctx) {
  const shown = new Map(); // svgId -> its layers, still without a box
  const placeholders = ctx.subscene ? subscenePlaceholders(design, ctx.subscene) : [];
  design.items.forEach(item => {
    if (isContainer(item)) return;
    if (isSubsceneRole(item)) {
      // only the open subscene's place shows: a box takes room (for the
      // stacks) but draws nothing, an entity image is its frame
      if (!placeholders.includes(item)) return;
      shown.set(item.svgId, item.kind === 'entity' ? [{ key: item.svgId, type: 'image', url: item.url, click: null }] : []);
      return;
    }
    if (item.kind === 'anchor') {
      const here = ctx.frame.filter(f => f.anchorId === item.svgId && f.url)
        .map(f => ({
          key: 'stage:' + f.entityId, type: 'image', url: f.url, entityId: f.entityId,
          click: f.divert ? { type: 'divert', divert: f.divert }
            : (f.options && f.options.length ? { type: 'options', entityId: f.entityId, options: f.options } : null),
        }));
      if (here.length) shown.set(item.svgId, here);
      return;
    }
    const role = actionRole(item);
    let click = null, choice = null;
    if (role) {
      if (role.kind === 'proceed') { if (!ctx.canProceed) return; click = { type: 'proceed' }; }
      else if (role.kind === 'regress') { if (!ctx.canRegress) return; click = { type: 'regress' }; }
      else if (role.kind === 'option') {
        const open = ctx.openOptions;
        choice = open && open.owner === role.owner ? open.options[role.n - 1] : null;
        if (!choice) return;
        click = { type: 'divert', divert: choice };
      }
      else {
        choice = ctx.atMenu ? ctx.diverts[role.n - 1] : null;
        if (!choice) return;
        click = { type: 'divert', divert: choice };
      }
    }
    if (item.kind === 'entity') {
      if (isSpeechRole(item)) {
        // a speech bubble goes with its text area's speech
        const key = idKey(item.svgId);
        const area = design.items.find(it => isSpeechArea(it) && idKey(itemRoleId(it)) === key);
        if (!area || !ctx.speech.get(area.svgId)) return;
      }
      shown.set(item.svgId, [{ key: item.svgId, type: 'image', url: item.url, click, option: role && role.kind === 'option' }]);
    } else {
      const style = `font-family:${item.fontFamily};font-size:${item.fontSize}px;color:${item.color};`;
      let html, pre = false, live = false;
      if (choice) html = escH(choice.label);
      else if (role) { html = escH(item.text); pre = true; } // a Continue / Back label
      else if (isSpeechArea(item)) {
        // Like a choice with nothing to offer, a speech area with nothing to
        // say is hidden rather than drawn as an empty box.
        html = ctx.speech.get(item.svgId) || '';
        if (!html) return;
        live = true;
      }
      else { html = escH(item.text); pre = true; }
      shown.set(item.svgId, [{ key: item.svgId, type: 'text', style, html, pre, live, click, option: !!role && role.kind === 'option' }]);
    }
  });
  const { boxes, hidden } = layoutBoxes(design, item => shown.has(item.svgId));
  const layers = [];
  design.items.forEach(item => {
    if (hidden.has(item.svgId)) return;
    (shown.get(item.svgId) || []).forEach(l => layers.push({ ...l, ...boxes.get(item.svgId) }));
  });
  const place = placeholders.find(it => !hidden.has(it.svgId));
  return { layers, subsceneBox: place ? boxes.get(place.svgId) : null };
}

/* ── IMAGE LIBRARY CATALOG ADAPTER ──
   Normalizes four catalog formats into one shape: { images: [{id, label, url,
   thumbnailUrl}], format }. Which format a URL points to is sniffed from its
   content (or, for the Markdown flavour, its extension), not declared up
   front, so the same "Add library" input accepts any of the four. */
const DEFAULT_CATALOG_FILENAME = 'gno-catalog.yaml';
const DEFAULT_CATALOG_MD_FILENAME = 'gno-catalog.md';

function slugFromPath(p) {
  const base = p.split('/').pop() || p;
  return slugify(base.replace(/\.[^.]+$/, '')) || base;
}

// gnō's own simple format: a YAML list where each item is either a bare
// relative path, or a single-key {id: relative_path} mapping. Paths are
// resolved against the catalog file's own URL, so plain string concatenation
// never has to happen — new URL() does the right thing for "dir/catalog.yaml"
// + "sub/img.png" as long as the catalog URL doesn't have a trailing slash
// swallowed beforehand.
function parseGnoSimpleCatalog(text, catalogUrl) {
  const data = jsyaml.load(text);
  const list = Array.isArray(data) ? data : [];
  const images = list.map((entry, i) => {
    let id, relPath;
    if (typeof entry === 'string') {
      relPath = entry;
      id = slugFromPath(entry);
    } else if (entry && typeof entry === 'object') {
      const keys = Object.keys(entry);
      id = keys[0];
      relPath = entry[keys[0]];
    } else {
      return null;
    }
    if (!relPath) return null;
    const url = new URL(relPath, catalogUrl).href;
    return { id: id || ('image-' + i), label: id || slugFromPath(relPath), url, thumbnailUrl: url };
  }).filter(Boolean);
  return { images, format: 'gno-simple' };
}

// gnō's simple format, Markdown flavour (gno-catalog.md): a restricted
// Markdown holding nothing but a bullet list of images, one per line —
//   * ![id](relative/path.svg)
// The alt text plays the role of the YAML key (the image id). Any line that
// isn't a list item wrapping a single image is ignored.
const MD_CATALOG_ITEM = /^\s*[*+-]\s+!\[([^\]]*)\]\(\s*(<[^>]+>|[^)\s]+)(?:\s+["'(][^)]*)?\s*\)\s*$/;

function parseGnoMarkdownCatalog(text, catalogUrl) {
  const images = [];
  text.split(/\r?\n/).forEach(line => {
    const m = MD_CATALOG_ITEM.exec(line);
    if (!m) return;
    const id = m[1].trim();
    const relPath = m[2].replace(/^<|>$/g, '');
    const url = new URL(relPath, catalogUrl).href;
    images.push({ id: id || slugFromPath(relPath), label: id || slugFromPath(relPath), url, thumbnailUrl: url });
  });
  return { images, format: 'gno-simple-md' };
}

function iiifLabelToString(label) {
  if (!label) return '';
  if (typeof label === 'string') return label;
  const firstLang = Object.values(label)[0];
  return Array.isArray(firstLang) ? firstLang.join(' ') : String(firstLang || '');
}

// Walks a Manifest's first Canvas -> AnnotationPage -> (painting) Annotation
// to find the actual image body, and prefers the Manifest's own `thumbnail`
// when present so large paintings don't have to be downloaded just to render
// a preview tile.
function iiifManifestImage(manifest) {
  const thumb = manifest.thumbnail && manifest.thumbnail[0] && manifest.thumbnail[0].id;
  let full = null;
  const canvas = manifest.items && manifest.items[0];
  const page = canvas && canvas.items && canvas.items[0];
  const anno = page && page.items && page.items.find(a => a.motivation === 'painting') || (page && page.items && page.items[0]);
  if (anno && anno.body) full = anno.body.id || (Array.isArray(anno.body) && anno.body[0] && anno.body[0].id);
  return { full: full || thumb, thumb: thumb || full };
}

function parseIiifCollection(json, catalogUrl) {
  const items = Array.isArray(json.items) ? json.items : [];
  const images = items.filter(it => it.type === 'Manifest' || it.type === 'Canvas').map((it, i) => {
    const label = iiifLabelToString(it.label) || slugFromPath(it.id || String(i));
    if (it.type === 'Manifest') {
      const { full, thumb } = iiifManifestImage(it);
      if (!full) return null;
      return { id: it.id || label, label, url: new URL(full, catalogUrl).href, thumbnailUrl: new URL(thumb || full, catalogUrl).href };
    }
    return null;
  }).filter(Boolean);
  return { images, format: 'iiif' };
}

function parseSchemaOrgGallery(json, catalogUrl) {
  const list = Array.isArray(json.image) ? json.image : (json.image ? [json.image] : []);
  const images = list.map((it, i) => {
    if (typeof it === 'string') {
      const url = new URL(it, catalogUrl).href;
      return { id: slugFromPath(it), label: slugFromPath(it), url, thumbnailUrl: url };
    }
    const url = it.contentUrl || it.url;
    if (!url) return null;
    const fullUrl = new URL(url, catalogUrl).href;
    const thumbUrl = it.thumbnailUrl ? new URL(it.thumbnailUrl, catalogUrl).href : fullUrl;
    const id = it.identifier || slugFromPath(url);
    return { id, label: it.name || id, url: fullUrl, thumbnailUrl: thumbUrl };
  }).filter(Boolean);
  return { images, format: 'schema.org' };
}

// Given whatever the user typed, returns the catalog file URLs to try, in
// order: a URL already ending in a recognized metadata extension is used
// as-is; anything else is treated as a directory and gnō's default catalog
// filenames are appended — gno-catalog.yaml first, gno-catalog.md as the
// fallback when the YAML one isn't there (normalizing a missing trailing
// slash first, since new URL() resolution — not plain concatenation — is what
// would otherwise silently drop the last path segment).
function resolveCatalogUrls(inputUrl) {
  if (/\.(ya?ml|json|md)$/i.test(inputUrl)) return [inputUrl];
  const dir = inputUrl.endsWith('/') ? inputUrl : inputUrl + '/';
  return [dir + DEFAULT_CATALOG_FILENAME, dir + DEFAULT_CATALOG_MD_FILENAME];
}

// Fetches the first candidate that exists. Any failure (404, or a network/CORS
// error, which is how many static servers surface a missing file) moves on to
// the next candidate; if none works, the first candidate's error is reported.
async function fetchCatalog(inputUrl) {
  let firstError = null;
  for (const catalogUrl of resolveCatalogUrls(inputUrl)) {
    try {
      const res = await fetch(catalogUrl);
      if (!res.ok) throw new Error(`HTTP ${res.status} fetching ${catalogUrl}`);
      return { text: await res.text(), catalogUrl };
    } catch (err) {
      if (!firstError) firstError = err;
    }
  }
  throw firstError;
}

function detectAndParseCatalog(text, catalogUrl) {
  if (/\.md$/i.test(new URL(catalogUrl).pathname)) return parseGnoMarkdownCatalog(text, catalogUrl);
  let json = null;
  try { json = JSON.parse(text); } catch (e) { /* not JSON — fall through to YAML */ }
  if (json) {
    const ctx = JSON.stringify(json['@context'] || '');
    if (json.type === 'Collection' || ctx.includes('iiif.io')) return parseIiifCollection(json, catalogUrl);
    if (json['@type'] === 'ImageGallery' || ctx.includes('schema.org')) return parseSchemaOrgGallery(json, catalogUrl);
    throw new Error('Unrecognized JSON catalog format');
  }
  return parseGnoSimpleCatalog(text, catalogUrl);
}

/* ── SCENARIO SVG BUILD / PARSE ──
   A scenario's editable model — { background, width, height, items } — is
   serialized to a standalone SVG file on download (scene/<slug>.svg) and
   reparsed back out of that same file on upload; `_presentation.yaml` itself
   only ever stores the id -> filename mapping, per spec, so the SVG is the
   single source of truth for a scenario's content. data-gno-* attributes
   carry the bookkeeping (which entity/library/image a placement came from)
   needed to reconstruct the model; an anchor's <g> gets only its id and
   data-gno-anchor marker (holding the same id) — no image — since the entity
   shown while dragging was only a design-time aid, never meant to be shed
   here. Its size travels as data-gno-width/height (its x/y is its center). A
   layout is an empty <g> too (data-gno-layout holding its direction), with
   its settings and child ids in data-gno-* attributes; its children stay
   where they are in the file's z-order rather than being nested in it. A text area is a <foreignObject> (data-gno-text marker) wrapping an
   XHTML <div>, since SVG <text> can't wrap long lines by itself; its font,
   size and color are written both inline (so any viewer honors them) and as
   data-gno-* attributes (so the model round-trips without parsing CSS).
   Both href and xlink:href are written for viewers that only understand the
   older SVG 1.1 external-reference syntax. */
function normalizeToSlug(s) {
  return (s || '')
    .normalize('NFD').replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '') || 'item';
}

function svgEscape(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// Fonts offered for text areas: the app's own three (with fallbacks, since an
// exported SVG opened elsewhere won't have the Google Fonts) plus common
// system faces. `value` is the CSS font-family stack stored on the item.
const TEXT_FONTS = [
  { label: 'Lora',           value: "Lora, Georgia, serif" },
  { label: 'Outfit',         value: "Outfit, Arial, sans-serif" },
  { label: 'JetBrains Mono', value: "'JetBrains Mono', 'Courier New', monospace" },
  { label: 'Georgia',        value: "Georgia, serif" },
  { label: 'Times New Roman', value: "'Times New Roman', Times, serif" },
  { label: 'Arial',          value: "Arial, Helvetica, sans-serif" },
  { label: 'Verdana',        value: "Verdana, Geneva, sans-serif" },
  { label: 'Courier New',    value: "'Courier New', monospace" },
];
// An anchor's default footprint (the diameter of the circle it was before
// anchors could be resized). Its x/y is the center of this box.
const ANCHOR_SIZE = 36;
const TEXT_DEFAULTS = { text: 'Text', fontFamily: TEXT_FONTS[0].value, fontSize: 18, color: '#1a1610' };
const LAYOUT_DEFAULTS = { justify: 'start', align: 'start', gap: 8 };

// A layout item from stored or uploaded fields, with anything unknown set to
// its default. Its x/y is its top-left corner, like a text area's.
function cleanLayout(it) {
  const num = (v, d) => (typeof v === 'number' && Number.isFinite(v) ? v : d);
  return {
    kind: 'layout',
    svgId: String(it.svgId || ''),
    direction: it.direction === 'row' ? 'row' : 'column',
    justify: LAYOUT_JUSTIFY.includes(it.justify) ? it.justify : LAYOUT_DEFAULTS.justify,
    align: LAYOUT_ALIGN.includes(it.align) ? it.align : LAYOUT_DEFAULTS.align,
    gap: Math.min(1000, Math.max(0, num(it.gap, LAYOUT_DEFAULTS.gap))),
    children: Array.isArray(it.children) ? [...new Set(it.children.filter(c => typeof c === 'string' && c))] : [],
    x: num(it.x, 0), y: num(it.y, 0), w: num(it.w, 200), h: num(it.h, 200),
  };
}

// A group from stored or uploaded fields: the ids of the items it holds, and
// the box around them (x/y its top-left corner; kept up to date by fitGroups). Children are listed back to front, the same
// order they have in the design's z-order.
function cleanGroup(it) {
  const num = (v, d) => (typeof v === 'number' && Number.isFinite(v) ? v : d);
  return {
    kind: 'group',
    svgId: String(it.svgId || ''),
    children: Array.isArray(it.children) ? [...new Set(it.children.filter(c => typeof c === 'string' && c))] : [],
    x: num(it.x, 0), y: num(it.y, 0), w: num(it.w, 0), h: num(it.h, 0),
  };
}

// Font family and color end up inside an inline style attribute, and can
// arrive from an uploaded file, so anything outside a conservative
// character set falls back to the default rather than being trusted.
function cleanFontFamily(v) {
  return typeof v === 'string' && /^[\w\s,'"-]{1,120}$/.test(v) ? v : TEXT_DEFAULTS.fontFamily;
}
function cleanColor(v) {
  return typeof v === 'string' && /^#[0-9a-fA-F]{6}$/.test(v) ? v.toLowerCase() : TEXT_DEFAULTS.color;
}
function cleanFontSize(v) {
  const n = parseFloat(v);
  return Number.isFinite(n) ? Math.min(300, Math.max(6, n)) : TEXT_DEFAULTS.fontSize;
}

function buildScenarioSvg(design) {
  const w = design.width || 960;
  const h = design.height || 540;
  const parts = [];
  parts.push(`<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">`);
  if (design.background && design.background.url) {
    const b = design.background;
    parts.push(`  <image id="background" x="0" y="0" width="${w}" height="${h}" href="${svgEscape(b.url)}" xlink:href="${svgEscape(b.url)}" preserveAspectRatio="xMidYMid slice" data-gno-library="${svgEscape(b.library)}" data-gno-image="${svgEscape(b.image)}" />`);
  }
  (design.items || []).forEach(item => {
    if (item.kind === 'entity') {
      parts.push(`  <image id="${svgEscape(item.svgId)}" x="${item.x}" y="${item.y}" width="${item.w}" height="${item.h}" href="${svgEscape(item.url)}" xlink:href="${svgEscape(item.url)}" data-gno-entity="${svgEscape(item.entityId)}" data-gno-library="${svgEscape(item.library)}" data-gno-image="${svgEscape(item.image)}" />`);
    } else if (item.kind === 'anchor') {
      parts.push(`  <g id="${svgEscape(item.svgId)}" data-gno-anchor="${svgEscape(item.svgId)}" data-gno-width="${item.w}" data-gno-height="${item.h}" transform="translate(${item.x},${item.y})"></g>`);
    } else if (item.kind === 'layout') {
      parts.push(`  <g id="${svgEscape(item.svgId)}" data-gno-layout="${item.direction}" data-gno-justify="${item.justify}" data-gno-align="${item.align}" data-gno-gap="${item.gap}" data-gno-children="${svgEscape(item.children.join(' '))}" data-gno-width="${item.w}" data-gno-height="${item.h}" transform="translate(${item.x},${item.y})"></g>`);
    } else if (item.kind === 'group') {
      parts.push(`  <g id="${svgEscape(item.svgId)}" data-gno-group="" data-gno-children="${svgEscape(item.children.join(' '))}" data-gno-width="${item.w}" data-gno-height="${item.h}" transform="translate(${item.x},${item.y})"></g>`);
    } else if (item.kind === 'text') {
      const style = `font-family:${item.fontFamily};font-size:${item.fontSize}px;color:${item.color};`
        + 'width:100%;height:100%;box-sizing:border-box;overflow:hidden;line-height:1.3;white-space:pre-wrap;overflow-wrap:anywhere;';
      parts.push(`  <foreignObject id="${svgEscape(item.svgId)}" x="${item.x}" y="${item.y}" width="${item.w}" height="${item.h}" data-gno-text="" data-gno-font="${svgEscape(item.fontFamily)}" data-gno-font-size="${item.fontSize}" data-gno-color="${svgEscape(item.color)}">`);
      parts.push(`    <div xmlns="http://www.w3.org/1999/xhtml" style="${svgEscape(style)}">${svgEscape(item.text)}</div>`);
      parts.push('  </foreignObject>');
    }
  });
  parts.push('</svg>');
  return parts.join('\n');
}

function parseScenarioSvg(svgText) {
  const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
  const root = doc.documentElement;
  const width = parseFloat(root.getAttribute('width')) || 960;
  const height = parseFloat(root.getAttribute('height')) || 540;
  let background = null;
  const items = [];
  Array.from(root.children).forEach(el => {
    const tag = el.tagName;
    if (tag === 'image' && el.getAttribute('id') === 'background') {
      background = {
        library: el.getAttribute('data-gno-library') || '',
        image: el.getAttribute('data-gno-image') || '',
        url: el.getAttribute('href') || '',
      };
    } else if (tag === 'image') {
      items.push({
        kind: 'entity',
        svgId: el.getAttribute('id') || '',
        entityId: el.getAttribute('data-gno-entity') || '',
        library: el.getAttribute('data-gno-library') || '',
        image: el.getAttribute('data-gno-image') || '',
        url: el.getAttribute('href') || '',
        x: parseFloat(el.getAttribute('x')) || 0,
        y: parseFloat(el.getAttribute('y')) || 0,
        w: parseFloat(el.getAttribute('width')) || 80,
        h: parseFloat(el.getAttribute('height')) || 80,
      });
    } else if (tag === 'g') {
      const marker = el.getAttribute('data-gno-anchor');
      const t = el.getAttribute('transform') || '';
      const m = /translate\(\s*([-\d.]+)[ ,]+([-\d.]+)\s*\)/.exec(t);
      if (el.getAttribute('data-gno-layout') != null) {
        items.push(cleanLayout({
          svgId: el.getAttribute('id') || '',
          direction: el.getAttribute('data-gno-layout'),
          justify: el.getAttribute('data-gno-justify'),
          align: el.getAttribute('data-gno-align'),
          gap: parseFloat(el.getAttribute('data-gno-gap')),
          children: (el.getAttribute('data-gno-children') || '').split(/\s+/).filter(Boolean),
          x: m ? parseFloat(m[1]) : 0,
          y: m ? parseFloat(m[2]) : 0,
          w: parseFloat(el.getAttribute('data-gno-width')),
          h: parseFloat(el.getAttribute('data-gno-height')),
        }));
      } else if (el.getAttribute('data-gno-group') != null) {
        items.push(cleanGroup({
          svgId: el.getAttribute('id') || '',
          children: (el.getAttribute('data-gno-children') || '').split(/\s+/).filter(Boolean),
          x: m ? parseFloat(m[1]) : 0,
          y: m ? parseFloat(m[2]) : 0,
          w: parseFloat(el.getAttribute('data-gno-width')),
          h: parseFloat(el.getAttribute('data-gno-height')),
        }));
      } else if (marker != null) {
        items.push({
          kind: 'anchor',
          svgId: el.getAttribute('id') || '',
          x: m ? parseFloat(m[1]) : 0,
          y: m ? parseFloat(m[2]) : 0,
          w: parseFloat(el.getAttribute('data-gno-width')) || ANCHOR_SIZE,
          h: parseFloat(el.getAttribute('data-gno-height')) || ANCHOR_SIZE,
        });
      }
    } else if (tag === 'foreignObject' && el.getAttribute('data-gno-text') != null) {
      const body = el.firstElementChild;
      items.push({
        kind: 'text',
        svgId: el.getAttribute('id') || '',
        text: body ? body.textContent : '',
        fontFamily: cleanFontFamily(el.getAttribute('data-gno-font')),
        fontSize: cleanFontSize(el.getAttribute('data-gno-font-size')),
        color: cleanColor(el.getAttribute('data-gno-color')),
        x: parseFloat(el.getAttribute('x')) || 0,
        y: parseFloat(el.getAttribute('y')) || 0,
        w: parseFloat(el.getAttribute('width')) || 200,
        h: parseFloat(el.getAttribute('height')) || 80,
      });
    }
  });
  return { background, width, height, items };
}

/* ── PERSISTED-SHAPE SANITIZERS ──
   Shared by every path that turns untrusted-ish stored data (a YAML side
   file, a browser-storage save, the autosave draft) back into live state:
   the zip-upload YAML parsers, the named Save/Load bundle below, and the
   startup draft-restore all accept the same four shapes, so validating them
   once here keeps that logic from drifting three separate ways. */
function sanitizeNodeMeta(raw) {
  const out = {};
  if (raw && typeof raw === 'object') {
    Object.keys(raw).forEach(title => {
      const n = raw[title];
      if (!n || typeof n !== 'object') return;
      const entry = {};
      if (typeof n.x === 'number' && typeof n.y === 'number') {
        entry.x = n.x;
        entry.y = n.y;
      }
      if (typeof n.color === 'string') entry.color = n.color;
      if (typeof n.annotation === 'string') entry.annotation = n.annotation;
      if (Object.keys(entry).length) out[title] = entry;
    });
  }
  return out;
}

function sanitizeImageLibraries(raw) {
  const out = {};
  if (raw && typeof raw === 'object') {
    Object.entries(raw).forEach(([id, url]) => {
      if (typeof url === 'string') out[id] = url;
    });
  }
  return out;
}

function sanitizeEntityAssociations(raw) {
  const out = {};
  if (raw && typeof raw === 'object') {
    Object.entries(raw).forEach(([entId, list]) => {
      if (!Array.isArray(list)) return;
      const clean = list
        .filter(a => a && typeof a.library === 'string' && typeof a.image === 'string')
        .map(a => ({
          library: a.library,
          image: a.image,
          labels: Array.isArray(a.labels) ? a.labels.filter(l => typeof l === 'string') : [],
        }));
      if (clean.length) out[entId] = clean;
    });
  }
  return out;
}

// "throne" / "@throne" -> "@throne" (the form narrative entity ids take), or
// null when it isn't a valid identifier — same character set as ID_RE in
// analyzeEntities, so a declared entity can later be written as @id in the text.
function normalizeEntityId(raw) {
  const id = String(raw == null ? '' : raw).trim().replace(/^@/, '');
  return /^[\p{L}\p{N}_'-]+$/u.test(id) ? '@' + id : null;
}

// "queen +  @king" -> "@queen + @king": every part normalized as
// normalizeEntityId does, kept in the order typed (see entityWrittenRef), or
// null if any part is invalid. Its key is entityGroupKey of the parts.
function normalizeEntityRef(raw) {
  const parts = String(raw == null ? '' : raw).split('+').map(normalizeEntityId);
  return parts.every(Boolean) ? entityWrittenRef(parts) : null;
}

// A reference's key: "@queen + @king" -> "@king + @queen".
function entityRefKey(ref) {
  return entityGroupKey(ref.split(' + '));
}

// Entities (and groups) declared in Presentation without being mentioned in
// the narrative, each as typed (members in the author's order) and only once
// per key.
function sanitizeExtraEntities(raw) {
  const out = [];
  if (Array.isArray(raw)) {
    raw.forEach(v => {
      const ref = normalizeEntityRef(v);
      if (ref && !out.some(r => entityRefKey(r) === entityRefKey(ref))) out.push(ref);
    });
  }
  return out;
}

// How the Player opens an entity's options: 'hover' (the default) or
// 'click'. Persisted as `player: { entity_options: … }` in the presentation.
const ENTITY_OPTIONS_MODES = ['hover', 'click'];
function sanitizeEntityOptionsMode(raw) {
  return ENTITY_OPTIONS_MODES.includes(raw) ? raw : 'hover';
}

// Rebuilds one placed item from stored data, or returns null to drop it.
function sanitizeScenarioItem(it) {
  if (!it || typeof it !== 'object') return null;
  const num = (v, d) => (typeof v === 'number' && Number.isFinite(v) ? v : d);
  if (it.kind === 'entity') return it;
  if (it.kind === 'anchor') {
    return { kind: 'anchor', svgId: String(it.svgId || ''), x: num(it.x, 0), y: num(it.y, 0), w: num(it.w, ANCHOR_SIZE), h: num(it.h, ANCHOR_SIZE) };
  }
  if (it.kind === 'layout') return cleanLayout(it);
  if (it.kind === 'group') return cleanGroup(it);
  if (it.kind === 'text') {
    return {
      kind: 'text',
      svgId: String(it.svgId || ''),
      text: typeof it.text === 'string' ? it.text : '',
      fontFamily: cleanFontFamily(it.fontFamily),
      fontSize: cleanFontSize(it.fontSize),
      color: cleanColor(it.color),
      x: num(it.x, 0), y: num(it.y, 0), w: num(it.w, 200), h: num(it.h, 80),
    };
  }
  return null;
}

function sanitizeScenarioDesigns(raw) {
  const out = {};
  if (raw && typeof raw === 'object') {
    Object.entries(raw).forEach(([name, design]) => {
      if (!design || typeof design !== 'object') return;
      const items = Array.isArray(design.items)
        ? design.items.map(sanitizeScenarioItem).filter(Boolean)
        : [];
      out[name] = {
        background: design.background && typeof design.background === 'object' ? design.background : null,
        width: typeof design.width === 'number' ? design.width : 960,
        height: typeof design.height === 'number' ? design.height : 540,
        items,
      };
    });
  }
  return out;
}

/* ── PACKAGE DECODERS ──
   Every way of opening a narrative ends in a decoded package
   { source, layout, presentation } brought up to GNO_VERSION. */

// Reads a presentation YAML into the decoded package's `presentation`,
// its scenario designs from the SVG files it lists (`files`: path -> text).
function decodePresentationYaml(text, files) {
  let data;
  try {
    data = jsyaml.load(text);
  } catch (err) {
    alert('Could not parse presentation YAML: ' + err.message);
    data = null;
  }
  const designs = {};
  if (data && data.scenarios && typeof data.scenarios === 'object') {
    for (const [scenarioId, path] of Object.entries(data.scenarios)) {
      if (typeof path !== 'string' || typeof files[path] !== 'string') continue;
      try {
        designs[scenarioId] = parseScenarioSvg(files[path]);
      } catch (e) { /* unreadable scenario file — skip, rest of the load still succeeds */ }
    }
  }
  return {
    image_libraries: data && data.image_libraries,
    entities: data && data.entities,
    extra_entities: data && data.extra_entities,
    player: data && data.player,
    scenario_designs: designs,
  };
}

// Reads a layout YAML into the decoded package's `layout`.
function decodeLayoutYaml(text) {
  try {
    const data = jsyaml.load(text);
    return (data && data.nodes) || {};
  } catch (err) {
    alert('Could not parse layout YAML: ' + err.message);
    return {};
  }
}

// Opening a zip: its manifest says the language version (none: version 1);
// the files the manifest names (else found by their suffix) are decoded
// into a package, which converters bring up to the current version.
// `data`: the zip as a File, Blob, ArrayBuffer or Uint8Array.
async function readZipPackage(data) {
  const zip = await JSZip.loadAsync(data);
  let files = {};
  for (const entry of Object.values(zip.files)) {
    if (!entry.dir) files[entry.name] = await entry.async('string');
  }
  let manifest = null;
  if (typeof files[MANIFEST_FILE] === 'string') {
    try { manifest = JSON.parse(files[MANIFEST_FILE]); } catch (e) { throw new Error(`${MANIFEST_FILE} is not valid JSON.`); }
  }
  const version = manifestVersion(manifest);
  const up = upgradeFiles(files, version);
  files = up.files;
  const names = Object.keys(files);
  const named = key => (manifest && typeof manifest[key] === 'string' && typeof files[manifest[key]] === 'string' ? manifest[key] : null);
  const narrativePath = named('narrative') || names.find(n => /\.(gno|md|txt)$/i.test(n));
  if (!narrativePath) throw new Error('No .gno/.md/.txt file found inside the zip.');
  const presentationPath = named('presentation') || names.find(n => /_presentation\.ya?ml$/i.test(n));
  // "_graph.yaml" is the current name; a bare "<name>.yaml" (not
  // "_presentation.yaml") is the pre-rename graph-layout file of early
  // version 1 zips.
  const graphPath = named('graph') || names.find(n => /_graph\.ya?ml$/i.test(n))
    || names.find(n => /\.ya?ml$/i.test(n) && !/_presentation\.ya?ml$/i.test(n));
  const bundle = {
    source: files[narrativePath],
    layout: graphPath ? decodeLayoutYaml(files[graphPath]) : {},
    presentation: presentationPath ? decodePresentationYaml(files[presentationPath], files) : {},
  };
  return { name: narrativePath.split('/').pop(), ...upgradeBundle(bundle, version, up.notes) };
}
/* ── BROWSER STORAGE: named saves ──
   A named save is one JSON bundle per name under STORAGE_PREFIX, holding the
   decoded package and its manifest (none: saved before versions existed, so
   version 1). The editor writes them; the editor and the player read them. */
function listSavedNarratives() {
  const names = [];
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key && key.startsWith(STORAGE_PREFIX)) names.push(key.slice(STORAGE_PREFIX.length));
    }
  } catch (e) { /* no storage: nothing saved */ }
  return names.sort((a, b) => a.localeCompare(b));
}

// The named save brought up to GNO_VERSION: { bundle, report }, or null when
// there is no save of that name.
function readSavedNarrative(name) {
  let raw = null;
  try { raw = localStorage.getItem(STORAGE_PREFIX + name); } catch (e) { /* no storage */ }
  if (raw === null) return null;
  let saved = null;
  try {
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && typeof parsed.source === 'string') saved = parsed;
  } catch (e) { /* not a JSON bundle — shouldn't happen under this prefix; read it as bare narrative text */ }
  return upgradeBundle(saved || { source: raw, layout: {}, presentation: {} }, manifestVersion(saved && saved.manifest));
}

/* ── PLAYER: shared helpers ── */
// Each scene with the last line of its body (`bodyEnd`), which the Player's
// playback needs.
function withSceneBounds(scenes, source) {
  const totalLines = source.split('\n').length;
  return scenes.map((s, i) => ({
    ...s,
    bodyEnd: (i + 1 < scenes.length ? scenes[i + 1].lineStart : totalLines) - 1,
  }));
}

// `catalogs`: { libraryId: { status, images } }, as fetched for the image
// libraries; an image is found only once its catalog has loaded.
function catalogImage(catalogs, libraryId, imageId) {
  const cat = catalogs[libraryId];
  if (!cat || cat.status !== 'loaded') return null;
  return cat.images.find(img => img.id === imageId) || null;
}

// Fetches and reads an image library's catalog: { images, format }.
async function loadCatalog(url) {
  const { text, catalogUrl } = await fetchCatalog(url);
  return detectAndParseCatalog(text, catalogUrl);
}
