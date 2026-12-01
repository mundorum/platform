/* gnō- Player: the <gno-player> Vue component, shared by the editor's
   Player view (authoring/index.html) and the standalone player
   (player/index.html). It plays one narrative, given as props: the .gno
   source and the presentation (scenario designs, entity associations, the
   fetched image-library catalogs, the entity options mode). It parses the
   source itself and keeps the reader's place; the page that hosts it owns the
   narrative. Needs Vue and lib/gno-core.js loaded before it, and
   lib/gno.css for its styles. Defines the global `GnoPlayer`.

   How playback works (beats, frames and subscenes, graphic mode) is in
   docs/architecture.md, "Player". */
(function () {
const { ref, computed, watch, onMounted, onBeforeUnmount } = Vue;

const TEMPLATE = `
<div
  class="gno-player" ref="root"
  :class="{resizing, fullscreen: isFullscreen, 'fs-stage': isFullscreen && !!playerStage}"
  @pointermove="pokeFsExit" @pointerdown="pokeFsExit"
>
  <div class="player-scroll">
    <div class="player-content" :class="{graphic: playerUseGraphic}">
      <div v-if="!playerCurrentScene" class="player-empty">
        No scenes to play yet.
      </div>
      <template v-else>
        <!-- full screen shows only the scene: no toolbar, warning or scene heading -->
        <div class="player-toolbar" v-if="!isFullscreen">
        <button class="player-tool-btn" title="Restart the narrative from its start scene" @click="playerRestart">
          <i class="ti ti-refresh"></i> Restart
        </button>
        <div class="player-toolbar-end">
        <div class="player-mode-toggle">
          <button
            :class="{active: playerUseGraphic}"
            :disabled="!playerDesign"
            :title="playerDesign ? 'Play on the scenario\\'s graphic presentation' : 'This scenario has no presentation set up (Presentation → Scenarios)'"
            @click="playerGraphic = true"
          ><i class="ti ti-photo"></i> Graphic</button>
          <button :class="{active: !playerUseGraphic}" title="Play as text" @click="playerGraphic = false">
            <i class="ti ti-align-left"></i> Text
          </button>
        </div>
        <button
          v-if="canFullscreen"
          class="player-tool-btn icon-only"
          :title="isFullscreen ? 'Leave full screen (Esc)' : 'Full screen'"
          @click="toggleFullscreen"
        ><i class="ti" :class="isFullscreen ? 'ti-minimize' : 'ti-maximize'"></i></button>
        </div>
        </div>
        <div class="player-warning" v-if="!hasExplicitStart && !isFullscreen">
          No scene marked <code>(*)</code> was found — beginning at the first scene instead.
        </div>
        <div class="scene-heading-block" v-if="!isFullscreen">
          <span class="scene-label">
            Scene
            <span class="scene-marker-badge" v-if="playerBaseScene.marker">{{ playerBaseScene.marker }}</span>
          </span>
          <span class="scene-title">{{ playerBaseScene.title }}</span>
          <span class="scene-scenario">Scenario: {{ playerBaseScene.scenario }}</span>
          <span class="scene-subscene" v-if="playerInSubscene"><i class="ti ti-picture-in-picture"></i> {{ playerCurrentScene.title }}</span>
        </div>

        <div v-if="playerStage" class="player-stage-wrap" :style="stageWrapStyle">
          <svg
            class="player-stage"
            xmlns="http://www.w3.org/2000/svg"
            v-bind="{viewBox: '0 0 ' + playerStage.width + ' ' + playerStage.height}"
          ><!-- v-bind object: this template is parsed as HTML, which would lowercase a :viewBox attribute name -->
            <!-- one group per frame: the scene, then each subscene over it in its own box -->
            <template v-for="fr in playerStage.frames" :key="fr.key">
              <rect v-if="fr.depth" class="stage-backdrop" x="0" y="0" :width="playerStage.width" :height="playerStage.height" />
              <g :transform="fr.transform" :class="{'stage-inert': !fr.top}">
                <rect v-if="fr.depth" class="stage-subscene-frame" x="0" y="0" :width="fr.width" :height="fr.height" />
                <image
                  v-if="fr.background"
                  x="0" y="0" :width="fr.width" :height="fr.height"
                  :href="fr.background" preserveAspectRatio="xMidYMid slice"
                />
                <foreignObject v-if="fr.html !== null" x="0" y="0" :width="fr.width" :height="fr.height">
                  <div class="player-stage-card" v-html="fr.html"></div>
                </foreignObject>
                <template v-for="layer in fr.layers" :key="layer.key">
                  <image
                    v-if="layer.type === 'image'"
                    :x="layer.x" :y="layer.y" :width="layer.w" :height="layer.h"
                    :href="layer.url" preserveAspectRatio="xMidYMid meet"
                    :class="{'stage-click': layer.click, 'stage-entity': layer.click && layer.entityId}"
                    @click="onStageClick(layer.click)"
                    @mouseenter="onStageLayerEnter(layer)" @mouseleave="onStageLayerLeave(layer)"
                  />
                  <foreignObject
                    v-else
                    :x="layer.x" :y="layer.y" :width="layer.w" :height="layer.h"
                    :class="{'stage-click': layer.click, 'stage-static': !layer.click && !layer.live}"
                    @click="onStageClick(layer.click)"
                    @mouseenter="onStageLayerEnter(layer)" @mouseleave="onStageLayerLeave(layer)"
                  >
                    <div class="player-stage-text" :class="{pre: layer.pre}" :style="layer.style" v-html="layer.html"></div>
                  </foreignObject>
                </template>
              </g>
            </template>
          </svg>
        </div>
        <template v-else>
          <div
            v-for="fr in playerTextFrames"
            :key="fr.key"
            :class="{'player-subscene-card': fr.depth, 'player-frame-under': !fr.top}"
          >
            <div class="player-subscene-head" v-if="fr.depth"><i class="ti ti-picture-in-picture"></i> {{ fr.title }}</div>
            <div v-html="fr.html"></div>
          </div>
        </template>

        <!-- the Player's own buttons, for what the design has no control for (over the stage in full screen) -->
        <div class="player-below">
        <div class="player-controls">
          <button
            v-if="playerShowBackButton"
            class="player-back-btn"
            :title="playerInSubscene ? 'Close the subscene' : 'Back to the previous pause'"
            @click="playerRegress"
          >
            <i v-if="playerInSubscene" class="ti ti-x"></i>
            <i v-else class="ti ti-player-play" style="transform: scaleX(-1)"></i>
          </button>
          <button
            v-if="playerShowContinueButton"
            class="player-continue-btn"
            title="Continue (Space)"
            @click="playerAdvance"
          >
            <i class="ti ti-player-play"></i>
          </button>
          <template v-else-if="playerShowMenu && playerCurrentScene.marker === 'end'">
            <div class="player-end-panel">
              <div class="player-end-title">— The End —</div>
              <button class="tb-btn ghost" @click="playerRestart"><i class="ti ti-refresh"></i> Restart</button>
            </div>
          </template>
          <div class="player-choices" v-else-if="playerShowMenu && playerCurrentScene.diverts.length">
            <button
              v-for="(d, i) in playerMenuDiverts"
              :key="i"
              class="player-choice-btn"
              @click="playerDivert(d)"
            >
              {{ d.label }} <i class="ti" :class="d.overlay ? 'ti-picture-in-picture' : 'ti-arrow-right'"></i>
            </button>
          </div>
          <div class="player-end-panel" v-else-if="playerShowMenu && !playerInSubscene && !playerHasEntityDiverts">
            <div class="player-end-title">No diverts lead out of this scene.</div>
            <button class="tb-btn ghost" @click="playerRestart"><i class="ti ti-refresh"></i> Restart</button>
          </div>
        </div>
        <div class="player-entity-diverts" v-if="playerEntityDivertButtons.length">
          <button
            v-for="d in playerEntityDivertButtons"
            :key="d.entityId"
            class="player-choice-btn"
            @click="playerDivert(d)"
          >
            <span class="pill-entity">{{ d.label }}</span>
            <span>{{ d.target }} <i class="ti" :class="d.overlay ? 'ti-picture-in-picture' : 'ti-arrow-right'"></i></span>
          </button>
        </div>
        <!-- entities with options and nothing on the stage to click: a button each, its options under it once opened -->
        <div class="player-entity-diverts" v-if="playerEntityOptionButtons.length || playerStageOptionFallbacks.length">
          <div
            v-for="e in playerEntityOptionButtons"
            :key="e.entityId"
            class="player-entity-options"
            @mouseenter="onOptionsHoverEnter(e.entityId, e.options)"
            @mouseleave="onOptionsHoverLeave"
          >
            <button
              class="player-choice-btn"
              :title="entityOptionsMode === 'hover' ? 'Point at it to see its options' : 'Click to see its options'"
              @click="toggleEntityOptions(e.entityId, e.options)"
            >
              <span class="pill-entity">{{ e.written }}</span>
              <i class="ti" :class="playerActiveOptions && playerActiveOptions.entityId === e.entityId ? 'ti-chevron-up' : 'ti-chevron-down'"></i>
            </button>
            <div class="player-option-list" v-if="playerActiveOptions && playerActiveOptions.entityId === e.entityId">
              <button v-for="o in e.options" :key="o.n" class="player-choice-btn" @click="playerDivert(o)">
                {{ o.label }} <i class="ti" :class="o.overlay ? 'ti-picture-in-picture' : (o.carry ? 'ti-walk' : 'ti-arrow-right')"></i>
              </button>
            </div>
          </div>
          <div
            v-if="playerStageOptionFallbacks.length"
            class="player-entity-options"
            @mouseenter="onOptionsHoverEnter(null, null)"
            @mouseleave="onOptionsHoverLeave"
          >
            <div class="player-option-list">
              <button v-for="o in playerStageOptionFallbacks" :key="o.n" class="player-choice-btn" @click="playerDivert(o)">
                <span class="pill-entity">{{ o.entity }}</span>
                <span>{{ o.label }} <i class="ti" :class="o.overlay ? 'ti-picture-in-picture' : (o.carry ? 'ti-walk' : 'ti-arrow-right')"></i></span>
              </button>
            </div>
          </div>
        </div>
        </div>
      </template>
    </div>
  </div>

  <!-- full screen: a way out without Esc (touch screens), shown while the pointer moves -->
  <button
    v-if="isFullscreen"
    class="player-fs-exit" :class="{shown: fsExitShown}"
    title="Leave full screen (Esc)"
    @click="toggleFullscreen" @mouseenter="holdFsExit(true)" @mouseleave="holdFsExit(false)"
  ><i class="ti ti-minimize"></i></button>

  <!-- Entities on stage: separate from the narrative text, scoped to the current scene -->
  <div class="panel-splitter" v-if="playerCurrentScene && !playerUseGraphic" title="Drag to resize the panel (double-click: default width)"
       @pointerdown="startEntitiesResize" @dblclick="resetEntitiesWidth"></div>
  <aside class="player-entities-panel" v-if="playerCurrentScene && !playerUseGraphic" :style="{width: entitiesWidth + 'px'}">
    <div class="nav-section-label">In this scene</div>
    <div v-if="playerEntityRoster.length === 0" class="player-entities-empty">No entities on stage yet.</div>
    <div v-for="e in playerEntityRoster" :key="e.id" class="player-entity-row">
      <span class="pill-entity">{{ e.id }}</span>
      <span class="state-chip" v-if="e.state">{{ e.state }}</span>
    </div>
  </aside>
</div>
`;

window.GnoPlayer = {
  name: 'GnoPlayer',
  props: {
    source: { type: String, default: '' },
    scenarioDesigns: { type: Object, default: () => ({}) },
    entityAssociations: { type: Object, default: () => ({}) },
    // { libraryId: { status, images } }: what catalogImage() reads
    libraryCatalogs: { type: Object, default: () => ({}) },
    entityOptionsMode: { type: String, default: 'hover' },
    // Whether the Player is on screen: it takes the Space key only then, and
    // starts at the start scene when it first shows.
    active: { type: Boolean, default: true },
    // Changing it sends the reader back to the start (a new narrative).
    restartKey: { type: Number, default: 0 },
  },
  template: TEMPLATE,
  setup(props) {
    /* ── Player state ──
       The reader's place is a stack of frames { sceneId, reveal } (reveal is
       the 1-based beat on screen). The bottom frame is the scene being
       played; a subscene divert ("~>") pushes a frame on top of it, drawn
       over it. Only the top frame advances and takes clicks; the frames below
       stay frozen where they were and come back when the subscene closes
       (its `action_regress` / back button). A plain divert ("->") taken
       anywhere, even inside a subscene, replaces the whole stack. */
    const playerStack = ref([]);

    const scenes = computed(() => parseGno(props.source));
    const entities = computed(() => analyzeEntities(props.source));
    const scenesWithBounds = computed(() => withSceneBounds(scenes.value, props.source));

    const hasExplicitStart = computed(() => scenesWithBounds.value.some(s => s.marker === 'start'));

    const startScene = computed(() =>
      scenesWithBounds.value.find(s => s.marker === 'start') || scenesWithBounds.value[0] || null
    );

    // Before the Player has been started, it shows the start scene.
    function playerFrameList() {
      if (playerStack.value.length) return playerStack.value;
      return startScene.value ? [{ sceneId: startScene.value.id, reveal: 1 }] : [];
    }
    function ensurePlayerStack() {
      if (!playerStack.value.length) initPlayer();
    }

    // Edits can remove a scene a subscene frame points to; the frames from
    // there up close. (A bottom frame whose scene is gone falls back to the
    // start scene, as before.)
    watch(scenesWithBounds, list => {
      const ids = new Set(list.map(s => s.id));
      const k = playerStack.value.findIndex((fr, i) => i > 0 && !ids.has(fr.sceneId));
      if (k > 0) playerStack.value.splice(k);
    });

    // Everything about each frame that doesn't depend on its beat — so
    // advancing doesn't re-parse the scene or replay its stage.
    const playerSceneData = computed(() => {
      const list = [];
      playerFrameList().forEach((fr, i) => {
        const scene = scenesWithBounds.value.find(s => s.id === fr.sceneId) || (i === 0 ? startScene.value : null);
        if (!scene) return;
        const playback = buildScenePlayback(scene, scene.bodyEnd, props.source, entities.value, fr.carried);
        const d = props.scenarioDesigns[scene.scenario];
        const design = d && (d.background || d.items.length) ? d : null;
        let stageFrames = [];
        if (design) {
          // who is on stage at each beat and where: depends on the anchors and
          // the Entity associations, so it recomputes when either is edited
          const anchorKeys = new Map(design.items.filter(it => it.kind === 'anchor').map(it => [idKey(it.svgId), it.svgId]));
          stageFrames = foldStageFrames(playback.events, props.entityAssociations, anchorKeys);
        }
        list.push({ scene, playback, design, stageFrames, stackIndex: i });
      });
      return list;
    });

    const playerFrames = computed(() => {
      const frames = playerFrameList();
      return playerSceneData.value.map((d, depth) => {
        const count = d.playback.beatsHtml.length;
        const reveal = Math.min(frames[d.stackIndex].reveal, Math.max(1, count));
        return { ...d, depth, beat: reveal - 1, atMenu: reveal >= count };
      });
    });
    const playerTopFrame = computed(() => playerFrames.value[playerFrames.value.length - 1] || null);
    const playerInSubscene = computed(() => playerFrames.value.length > 1);

    const playerRevealCount = computed({
      get: () => (playerTopFrame.value ? playerTopFrame.value.beat + 1 : 1),
      set: v => {
        ensurePlayerStack();
        const top = playerTopFrame.value;
        const fr = top && playerStack.value[top.stackIndex];
        if (fr) fr.reveal = v;
      },
    });

    // The scene the reader is acting on: the top frame's.
    const playerCurrentScene = computed(() => (playerTopFrame.value ? playerTopFrame.value.scene : null));
    // The scene being played underneath any subscenes.
    const playerBaseScene = computed(() => (playerFrames.value[0] ? playerFrames.value[0].scene : null));

    const playerPlayback = computed(() => (playerTopFrame.value
      ? playerTopFrame.value.playback
      : { beatsHtml: [], rosters: [], events: [], speeches: [], entityDiverts: [], entityOptions: [], stages: [] }));
    const playerBeats = computed(() => playerPlayback.value.beatsHtml);

    // Only the current beat is shown — each pause clears the screen rather
    // than appending, so the reader always sees just what's new.
    const playerCurrentBeat = computed(() => playerBeats.value[playerRevealCount.value - 1] || '');

    // The text view: every frame's current beat, the subscenes as cards over
    // (after) the dimmed scene they opened from.
    const playerTextFrames = computed(() => playerFrames.value.map((fr, i, all) => ({
      key: fr.depth + ':' + fr.scene.id + ':' + fr.beat,
      depth: fr.depth,
      top: i === all.length - 1,
      title: fr.scene.title,
      html: fr.playback.beatsHtml[fr.beat] || '',
    })));

    // Which entities are "on stage" as of the currently-revealed beat — a
    // separate, scene-scoped roster independent of the scene text itself.
    const playerEntityRoster = computed(() => playerPlayback.value.rosters[playerRevealCount.value - 1] || []);

    // True once the last beat of the scene is on screen — diverts (or the end
    // screen) appear right alongside it; picking a divert is itself the pause,
    // so no separate advance is needed to reveal them.
    const playerShowMenu = computed(() => !!playerTopFrame.value && playerTopFrame.value.atMenu);

    // Going back: within a scene, to the previous beat; in a subscene, out of
    // it, back to the scene it opened over.
    const playerCanRegress = computed(() => playerInSubscene.value || playerRevealCount.value > 1);

    /* ── Player: graphic mode ──
       Playing on the scenario's designed SVG is the default whenever the
       scene's scenario has a design; `playerGraphic` is only the reader's
       preference for it (the Text button turns it off). A scenario with no
       design always plays as text, whatever the preference. The mode follows
       the bottom frame: its subscenes are drawn on its stage (as text cards
       when they have no design of their own), and in the text view
       everything is text. */
    const playerGraphic = ref(true);

    const playerDesign = computed(() => (playerFrames.value[0] ? playerFrames.value[0].design : null));
    const playerUseGraphic = computed(() => playerGraphic.value && !!playerDesign.value);

    // The graphic controls the top frame offers, so the Player falls back to
    // its plain buttons for the ones it lacks.
    const playerActionSlots = computed(() => {
      const top = playerTopFrame.value;
      return playerUseGraphic.value && top && top.design
        ? scenarioActionSlots(top.design)
        : { proceed: false, regress: false, choices: new Set(), options: new Set() };
    });

    /* ── Player: entity options ──
       An entity with options ("  * Label -> Target" under its line) shows
       them when the reader clicks it or, as the narrative's presentation
       says (Presentation → Player), passes the pointer over it. Only one
       entity's options are open at a time, and only in the top frame; they
       close at any move to another beat or scene. `playerOpenOptions` is
       { key, entityId, owner, options }, `key` naming the moment it was
       opened at, so it is ignored once that moment is gone. */
    const playerOpenOptions = ref(null);
    let optionsCloseTimer = null;
    const playerMomentKey = computed(() => {
      const top = playerTopFrame.value;
      return top ? `${top.depth}:${top.scene.id}:${top.beat}` : '';
    });
    const playerActiveOptions = computed(() => {
      const o = playerOpenOptions.value;
      return o && o.key === playerMomentKey.value ? o : null;
    });
    function cancelOptionsClose() {
      if (optionsCloseTimer) { clearTimeout(optionsCloseTimer); optionsCloseTimer = null; }
    }
    function closeEntityOptions() {
      cancelOptionsClose();
      playerOpenOptions.value = null;
    }
    function openEntityOptions(entityId, options) {
      cancelOptionsClose();
      if (!options || !options.length) return;
      playerOpenOptions.value = { key: playerMomentKey.value, entityId, owner: optionOwnerKey(options[0].entity), options };
    }
    // In hover mode a click only opens (the pointer already did, and on a
    // touch screen the tap is the only way in), so it never closes them.
    function toggleEntityOptions(entityId, options) {
      const open = playerActiveOptions.value;
      if (open && open.entityId === entityId && !playerOptionsOnHover.value) closeEntityOptions();
      else openEntityOptions(entityId, options);
    }
    // Hover mode: the pointer opens an entity's options on entering it, and
    // they stay open while it moves on to them (the options, or the Player's
    // own buttons for them); leaving both closes them after a short grace.
    const playerOptionsOnHover = computed(() => props.entityOptionsMode === 'hover');
    function onOptionsHoverEnter(entityId, options) {
      if (!playerOptionsOnHover.value) return;
      if (options) openEntityOptions(entityId, options);
      else cancelOptionsClose();
    }
    function onOptionsHoverLeave() {
      if (!playerOptionsOnHover.value) return;
      cancelOptionsClose();
      optionsCloseTimer = setTimeout(() => { optionsCloseTimer = null; playerOpenOptions.value = null; }, 350);
    }
    function onStageLayerEnter(layer) {
      if (layer.click && layer.click.type === 'options') onOptionsHoverEnter(layer.click.entityId, layer.click.options);
      else if (layer.option) onOptionsHoverEnter(null, null);
    }
    function onStageLayerLeave(layer) {
      if ((layer.click && layer.click.type === 'options') || layer.option) onOptionsHoverLeave();
    }

    // `subscene`: the scenario of the subscene open over this frame, if any;
    // `openOptions`: the entity options open in it (the top frame only).
    function frameStage(fr, subscene, openOptions = null) {
      const design = fr.design;
      const frame = (fr.stageFrames[fr.beat] || []).map(f => {
        const img = f.assoc && catalogImage(props.libraryCatalogs, f.assoc.library, f.assoc.image);
        return { ...f, url: img ? img.url : '' };
      });
      return buildPlayerStage(design, {
        frame,
        speech: routeSpeech(fr.playback.speeches[fr.beat] || [], design),
        diverts: fr.scene.diverts,
        atMenu: fr.atMenu,
        canProceed: !fr.atMenu,
        canRegress: fr.depth > 0 || fr.beat > 0,
        subscene,
        openOptions,
      });
    }

    // The stage: the bottom frame's design, then each subscene over the frame
    // it opened from, in the box that frame's design names for it (else
    // centered), behind a backdrop that dims (and blocks) what lies below.
    // Each frame's box is in its parent's units; the transforms compose.
    const playerStage = computed(() => {
      const base = playerDesign.value;
      if (!base || !playerUseGraphic.value) return null;
      const all = playerFrames.value;
      let parent = null; // { abs: {x, y, scale}, w, h, place }
      const frames = all.map((fr, i) => {
        const next = all[i + 1];
        const stage = fr.design ? frameStage(fr, next ? next.scene.scenario : null, next ? null : playerActiveOptions.value) : { layers: [], subsceneBox: null };
        const local = parent
          ? subsceneBox(fr.design, parent.w, parent.h, parent.place)
          : { x: 0, y: 0, w: base.width, h: base.height, scale: 1 };
        const abs = parent
          ? { x: parent.abs.x + parent.abs.scale * local.x, y: parent.abs.y + parent.abs.scale * local.y, scale: parent.abs.scale * local.scale }
          : { x: 0, y: 0, scale: 1 };
        parent = { abs, w: local.w, h: local.h, place: stage.subsceneBox };
        return {
          key: fr.depth + ':' + fr.scene.id,
          depth: fr.depth,
          top: i === all.length - 1,
          transform: `translate(${abs.x} ${abs.y}) scale(${abs.scale})`,
          width: local.w,
          height: local.h,
          background: fr.design && fr.design.background && fr.design.background.url ? fr.design.background.url : '',
          layers: stage.layers,
          html: fr.design ? null : (fr.playback.beatsHtml[fr.beat] || ''),
        };
      });
      return { width: base.width, height: base.height, frames };
    });

    // Plain-button fallbacks for whatever the design has no graphic control for.
    const playerShowContinueButton = computed(() =>
      !playerShowMenu.value && !playerActionSlots.value.proceed
    );
    const playerShowBackButton = computed(() =>
      playerCanRegress.value && !playerActionSlots.value.regress
    );
    const playerMenuDiverts = computed(() => {
      const diverts = playerCurrentScene.value ? playerCurrentScene.value.diverts : [];
      return diverts.filter((_, i) => !playerActionSlots.value.choices.has(i + 1));
    });
    // Entity diverts of the top frame with nothing on the stage to click:
    // every one in the text view, and in the graphic one those whose entity
    // isn't drawn (no image or no anchor).
    const playerEntityDivertButtons = computed(() => {
      const top = playerTopFrame.value;
      if (!top) return [];
      const list = top.playback.entityDiverts[top.beat] || [];
      const stage = playerStage.value;
      if (!stage) return list;
      const topLayers = stage.frames[stage.frames.length - 1].layers;
      const drawn = new Set(topLayers.filter(l => l.entityId && l.click).map(l => l.entityId));
      return list.filter(d => !drawn.has(d.entityId));
    });

    // Entities of the top frame with options and nothing on the stage to
    // click: every one in the text view, and in the graphic one those not
    // drawn. Each is a button opening its options, listed under it.
    const playerEntityOptionButtons = computed(() => {
      const top = playerTopFrame.value;
      if (!top) return [];
      const list = top.playback.entityOptions[top.beat] || [];
      const stage = playerStage.value;
      if (!stage) return list;
      const topLayers = stage.frames[stage.frames.length - 1].layers;
      const drawn = new Set(topLayers.filter(l => l.entityId && l.click).map(l => l.entityId));
      return list.filter(e => !drawn.has(e.entityId));
    });
    // The open options of an entity drawn on the stage that the design has no
    // `<owner>.action_N` for: the Player's own buttons stand in for them.
    const playerStageOptionFallbacks = computed(() => {
      const open = playerActiveOptions.value;
      const stage = playerStage.value;
      if (!open || !stage) return [];
      const topLayers = stage.frames[stage.frames.length - 1].layers;
      if (!topLayers.some(l => l.entityId === open.entityId && l.click)) return [];
      const slots = playerActionSlots.value.options;
      return open.options.filter(o => !slots.has(open.owner + '.action_' + o.n));
    });

    // Whether some entity on stage offers a way out, drawn or not.
    const playerHasEntityDiverts = computed(() => {
      const beat = playerRevealCount.value - 1;
      return (playerPlayback.value.entityDiverts[beat] || []).length > 0
        || (playerPlayback.value.entityOptions[beat] || []).length > 0;
    });

    function initPlayer() {
      const s = startScene.value;
      playerStack.value = s ? [{ sceneId: s.id, reveal: 1 }] : [];
    }

    function playerAdvance() {
      if (playerRevealCount.value < playerBeats.value.length) {
        playerRevealCount.value++;
      }
    }

    // Back to the beat before the last pause (the reverse of advancing) — or,
    // in a subscene, out of it.
    function playerRegress() {
      ensurePlayerStack();
      if (playerStack.value.length > 1) playerStack.value.pop();
      else if (playerRevealCount.value > 1) playerRevealCount.value--;
    }

    function onStageClick(click) {
      if (!click) return;
      if (click.type === 'options') { toggleEntityOptions(click.entityId, click.options); return; }
      closeEntityOptions();
      if (click.type === 'proceed') playerAdvance();
      else if (click.type === 'regress') playerRegress();
      else if (click.type === 'divert') playerDivert(click.divert);
    }

    // Takes a divert ({ target, overlay, carry }): a subscene opens over the
    // current scene; any other divert leaves for its target, closing open
    // subscenes. An option with "=>" (`carry`) takes its entity along: it is
    // on stage in the target from the start, with the states it had here.
    function playerDivert(divert) {
      const target = scenesWithBounds.value.find(s => s.title.toLowerCase() === divert.target.toLowerCase());
      if (!target) return;
      closeEntityOptions();
      const top = playerTopFrame.value;
      ensurePlayerStack();
      const frame = { sceneId: target.id, reveal: 1 };
      if (divert.carry && divert.entityId) {
        const here = top && top.playback.stages[top.beat];
        const entry = here && here.get(divert.entityId);
        frame.carried = [entry || { entityId: divert.entityId, members: null, written: divert.entity || divert.entityId, states: [] }];
      }
      if (divert.overlay) playerStack.value.push(frame);
      else playerStack.value = [frame];
    }

    function playerRestart() {
      initPlayer();
    }

    // Shown for the first time (the editor's Player tab), or reset by the
    // page (another narrative was loaded): back to the start scene.
    watch(() => props.active, a => {
      if (a && !playerStack.value.length) initPlayer();
    }, { immediate: true });
    watch(() => props.restartKey, () => { playerStack.value = []; });

    function onPlayerKeydown(e) {
      if (!props.active || e.code !== 'Space') return;
      const tag = (e.target && e.target.tagName) || '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'BUTTON') return;
      e.preventDefault();
      playerAdvance();
    }

    /* ── Entities panel width (text view) ──
       A per-browser convenience in its own localStorage key, like the
       editor's panel widths. */
    const ENTITIES_WIDTH_KEY = 'gno-player-entities-width';
    const ENTITIES_DEFAULT_WIDTH = 220;
    const ENTITIES_WIDTH_LIMITS = [160, 560];
    const entitiesWidth = ref(ENTITIES_DEFAULT_WIDTH);
    try {
      const w = Number(localStorage.getItem(ENTITIES_WIDTH_KEY));
      if (w) entitiesWidth.value = Math.min(ENTITIES_WIDTH_LIMITS[1], Math.max(ENTITIES_WIDTH_LIMITS[0], w));
    } catch (e) { /* no storage: default */ }
    const resizing = ref(false);
    function saveEntitiesWidth() {
      try { localStorage.setItem(ENTITIES_WIDTH_KEY, String(entitiesWidth.value)); } catch (e) { /* ignore */ }
    }
    // The panel sits right of its splitter, so it grows as the pointer moves left.
    function startEntitiesResize(e) {
      if (e.button !== 0) return;
      e.preventDefault();
      const splitter = e.currentTarget;
      const startX = e.clientX;
      const start = entitiesWidth.value;
      const [lo, hi] = ENTITIES_WIDTH_LIMITS;
      splitter.classList.add('active');
      resizing.value = true;
      const move = ev => {
        const w = start - (ev.clientX - startX);
        entitiesWidth.value = Math.round(Math.min(hi, window.innerWidth - 240, Math.max(lo, w)));
      };
      const up = () => {
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', up);
        splitter.classList.remove('active');
        resizing.value = false;
        saveEntitiesWidth();
      };
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', up);
    }
    function resetEntitiesWidth() {
      entitiesWidth.value = ENTITIES_DEFAULT_WIDTH;
      saveEntitiesWidth();
    }

    /* ── Full screen ──
       The whole Player (stage, controls, entities panel) fills the screen;
       Esc or the same button leaves it. Hidden where the browser has no
       element full screen (e.g. Safari on iPhone). */
    const root = ref(null);
    const isFullscreen = ref(false);
    const canFullscreen = !!(document.fullscreenEnabled || document.webkitFullscreenEnabled);
    function fullscreenElement() {
      return document.fullscreenElement || document.webkitFullscreenElement || null;
    }
    function onFullscreenChange() {
      isFullscreen.value = !!root.value && fullscreenElement() === root.value;
      onViewportResize();
      if (isFullscreen.value) pokeFsExit();
      else { clearTimeout(fsExitTimer); fsExitShown.value = false; }
    }

    // The exit button shows while the pointer moves (or a finger taps) and
    // fades out after a moment, unless the pointer rests on it.
    const fsExitShown = ref(false);
    let fsExitTimer = null;
    let fsExitHeld = false;
    function pokeFsExit() {
      if (!isFullscreen.value) return;
      fsExitShown.value = true;
      clearTimeout(fsExitTimer);
      if (!fsExitHeld) fsExitTimer = setTimeout(() => { fsExitShown.value = false; }, 2500);
    }
    function holdFsExit(held) {
      fsExitHeld = held;
      pokeFsExit();
    }

    /* In full screen the stage fills the screen, keeping its proportion, but
       grows no larger than its background's own resolution: the background
       covers the design's W×H (`slice`), so drawing the design at k times its
       size draws the background at k·max(W/iw, H/ih) of its pixels, which
       must stay ≤ 1. It never shrinks below the design's size unless the
       screen is smaller (as outside full screen). With no background, the
       design's size is the limit. Sizes are CSS pixels. */
    const viewport = ref({ w: window.innerWidth, h: window.innerHeight });
    function onViewportResize() {
      viewport.value = { w: window.innerWidth, h: window.innerHeight };
    }
    const backgroundSizes = ref({});   // url -> { w, h } once the image has loaded
    const stageBackground = computed(() => (playerStage.value ? playerStage.value.frames[0].background : ''));
    watch(stageBackground, url => {
      if (!url || url in backgroundSizes.value) return;
      backgroundSizes.value = { ...backgroundSizes.value, [url]: null };
      const img = new Image();
      img.onload = () => {
        if (img.naturalWidth && img.naturalHeight) backgroundSizes.value = { ...backgroundSizes.value, [url]: { w: img.naturalWidth, h: img.naturalHeight } };
      };
      img.src = url;
    }, { immediate: true });
    const stageWrapStyle = computed(() => {
      const st = playerStage.value;
      if (!st) return {};
      if (!isFullscreen.value) return { maxWidth: st.width + 'px' };
      const W = st.width, H = st.height;
      const fit = Math.min(viewport.value.w / W, viewport.value.h / H);
      const bg = backgroundSizes.value[stageBackground.value];
      const limit = Math.max(1, bg ? Math.min(bg.w / W, bg.h / H) : 1);
      const k = Math.min(fit, limit);
      return { width: Math.floor(W * k) + 'px', height: Math.floor(H * k) + 'px' };
    });
    function toggleFullscreen() {
      const el = root.value;
      if (!el) return;
      if (fullscreenElement() === el) {
        const exit = document.exitFullscreen || document.webkitExitFullscreen;
        if (exit) exit.call(document);
        return;
      }
      const request = el.requestFullscreen || el.webkitRequestFullscreen;
      if (!request) return;
      const p = request.call(el);
      if (p && p.catch) p.catch(() => { /* refused (no user gesture, policy): stay as is */ });
    }

    onMounted(() => {
      window.addEventListener('keydown', onPlayerKeydown);
      window.addEventListener('resize', onViewportResize);
      document.addEventListener('fullscreenchange', onFullscreenChange);
      document.addEventListener('webkitfullscreenchange', onFullscreenChange);
    });
    onBeforeUnmount(() => {
      window.removeEventListener('keydown', onPlayerKeydown);
      window.removeEventListener('resize', onViewportResize);
      clearTimeout(fsExitTimer);
      document.removeEventListener('fullscreenchange', onFullscreenChange);
      document.removeEventListener('webkitfullscreenchange', onFullscreenChange);
      cancelOptionsClose();
    });

    return {
      root, isFullscreen, canFullscreen, toggleFullscreen, fsExitShown, pokeFsExit, holdFsExit, stageWrapStyle,
      entitiesWidth, resizing, startEntitiesResize, resetEntitiesWidth,
      hasExplicitStart, playerCurrentScene, playerBaseScene, playerShowMenu,
      playerEntityRoster, playerInSubscene, playerTextFrames,
      playerGraphic, playerDesign, playerUseGraphic, playerStage, playerShowContinueButton, playerShowBackButton, playerMenuDiverts,
      playerEntityDivertButtons, playerHasEntityDiverts, onStageClick,
      playerEntityOptionButtons, playerStageOptionFallbacks, playerActiveOptions, toggleEntityOptions,
      onOptionsHoverEnter, onOptionsHoverLeave, onStageLayerEnter, onStageLayerLeave,
      playerAdvance, playerRegress, playerDivert, playerRestart,
    };
  },
};
})();
