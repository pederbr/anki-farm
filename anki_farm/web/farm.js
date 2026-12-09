/* Anki Farm UI.
 *
 * Renders whatever state Python sends via AnkiFarm.render() and reports the
 * player's intents back with pycmd("farm:{...}"). No game rules live here.
 */
(() => {
  "use strict";

  const SHEET_COLS_PER_CROP = 6;
  const MAX_STAGE = 5; // the crop sheet has 5 growth stages

  let cat = null; // catalog: species, tier names, ...
  let state = null;
  let settings = {};
  let soundOn = true;
  // which window this page is: "farm", or one of the pages "almanac" |
  // "settings" | "howto" (each opens in its own window)
  let view = "farm";
  let shopOpen = false; // the shop stays out of the way until its icon is clicked
  let selectedSeed = null; // species picked in the bag for click-to-plant
  let press = null; // pointer down, maybe about to drag
  let drag = null; // active drag
  const el = {};

  // ---- sound --------------------------------------------------------------
  // Tiny chiptune synth on WebAudio: square/triangle blips, no audio files.

  const Sfx = (() => {
    let ctx = null;
    const audio = () => {
      if (!ctx) {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return null;
        ctx = new AC();
      }
      if (ctx.state === "suspended") ctx.resume();
      return ctx;
    };
    const midi = (n) => 440 * Math.pow(2, (n - 69) / 12);

    // one note: midi number, start offset (s), length (s)
    function note(n, at, len, { type = "square", vol = 0.06, slideTo = null } = {}) {
      const a = audio();
      if (!a) return;
      const t = a.currentTime + at;
      const osc = a.createOscillator();
      const gain = a.createGain();
      osc.type = type;
      osc.frequency.setValueAtTime(midi(n), t);
      if (slideTo !== null) osc.frequency.exponentialRampToValueAtTime(midi(slideTo), t + len);
      gain.gain.setValueAtTime(vol, t);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + len);
      osc.connect(gain).connect(a.destination);
      osc.start(t);
      osc.stop(t + len + 0.02);
    }

    const sounds = {
      pick: () => note(84, 0, 0.04, { vol: 0.03 }),
      plant: () => {
        note(60, 0, 0.06, { type: "triangle", vol: 0.12 });
        note(67, 0.05, 0.08, { type: "triangle", vol: 0.1 });
      },
      move: () => note(64, 0, 0.05, { type: "triangle", vol: 0.08 }),
      swap: () => {
        note(67, 0, 0.05, { type: "triangle", vol: 0.08 });
        note(62, 0.05, 0.05, { type: "triangle", vol: 0.08 });
      },
      // higher tiers merge with a higher, longer arpeggio
      merge: (tier) => {
        const root = 60 + tier * 2;
        [0, 4, 7, 12].slice(0, Math.min(2 + tier, 4)).forEach((iv, i) => note(root + iv, i * 0.06, 0.1));
      },
      discover: () => [79, 84, 88, 91].forEach((n, i) => note(n, 0.25 + i * 0.07, 0.12, { vol: 0.04 })),
      golden: () => {
        [72, 76, 79, 84].forEach((n, i) => note(n, i * 0.09, 0.14));
        note(88, 0.4, 0.5, { vol: 0.05 });
        note(76, 0.4, 0.5, { type: "triangle", vol: 0.08 });
      },
      reward: () => {
        note(83, 0, 0.06, { vol: 0.04 });
        note(88, 0.06, 0.18, { vol: 0.04 });
      },
      packet: () =>
        [72, 72, 76, 79, 76, 79, 84].forEach((n, i) =>
          note(n, i * 0.08, i === 6 ? 0.35 : 0.08, { vol: 0.05 }),
        ),
      error: () => note(45, 0, 0.12, { vol: 0.05, slideTo: 38 }),
      coin: () => {
        note(88, 0, 0.05, { vol: 0.04 });
        note(93, 0.05, 0.16, { vol: 0.04 });
      },
      expand: () =>
        [60, 64, 67, 72, 67, 72, 76].forEach((n, i) =>
          note(n, i * 0.07, 0.09, { type: "triangle", vol: 0.1 }),
        ),
    };

    return {
      play(name, arg) {
        if (!soundOn || !sounds[name]) return;
        try {
          sounds[name](arg);
        } catch (e) {
          /* audio is a nicety; never break the game over it */
        }
      },
    };
  })();

  // ---- sprites ------------------------------------------------------------

  function spritePos(sheet, col) {
    const row = Math.floor(sheet / 2);
    const c = (sheet % 2) * SHEET_COLS_PER_CROP + col;
    return `calc(var(--sprite) * -${c}) calc(var(--sprite) * -${row})`;
  }

  function stageCol(tier) {
    // columns per crop: portrait, grown, ..., seeds
    const stage = Math.min(tier, MAX_STAGE);
    return SHEET_COLS_PER_CROP - stage;
  }

  function spriteEl(species, tier) {
    const div = document.createElement("div");
    div.className = "sprite";
    div.style.backgroundPosition = spritePos(cat.species[species].sheet, stageCol(tier));
    return div;
  }

  function plantEl(species, tier) {
    const p = document.createElement("div");
    p.className = `plant t${tier} r-${cat.species[species].rarity}`;
    p.appendChild(spriteEl(species, tier));
    if (tier >= 6) {
      for (let i = 0; i < 3; i++) {
        const s = document.createElement("span");
        s.className = "spark";
        p.appendChild(s);
      }
    }
    const badge = document.createElement("span");
    badge.className = "tier";
    badge.textContent = tier;
    p.appendChild(badge);
    return p;
  }

  function price(species, tier) {
    return state.prices[species][tier - 1];
  }

  function describe(species, tier) {
    const s = cat.species[species];
    return `${s.name} · ${cat.tierNames[tier]} (${tier}/${cat.maxTier}) · ${cat.rarities[s.rarity]} · sells for ${price(species, tier)}`;
  }

  // ---- skeleton -----------------------------------------------------------

  function build() {
    const root = document.getElementById("farm-root");
    root.innerHTML = `
      <div class="farm">
        <header class="bar">
          <h1>Anki Farm</h1>
          <div class="stats"></div>
          <button class="shop-btn" title="Shop" aria-label="Shop" aria-expanded="false">
            <svg viewBox="0 0 16 16" width="22" height="22" shape-rendering="crispEdges" fill="currentColor" aria-hidden="true">
              <rect x="1" y="2" width="3" height="2"/><rect x="3" y="4" width="2" height="7"/>
              <rect x="5" y="5" width="10" height="2"/><rect x="5" y="7" width="9" height="2"/><rect x="5" y="9" width="8" height="2"/>
              <rect x="4" y="11" width="10" height="1"/>
              <rect x="5" y="13" width="2" height="2"/><rect x="11" y="13" width="2" height="2"/>
            </svg>
          </button>
          <div class="menu-wrap">
            <button class="menu-btn" title="Menu" aria-label="Menu" aria-haspopup="true" aria-expanded="false">
              <svg viewBox="0 0 16 16" width="22" height="22" shape-rendering="crispEdges" fill="currentColor" aria-hidden="true">
                <rect x="2" y="3" width="12" height="2"/><rect x="2" y="7" width="12" height="2"/><rect x="2" y="11" width="12" height="2"/>
              </svg>
            </button>
            <div class="menu" role="menu" hidden>
              <button role="menuitem" data-view="almanac">Almanac</button>
              <button role="menuitem" data-view="garden">Trophy Garden</button>
              <button role="menuitem" data-view="settings">Settings</button>
              <button role="menuitem" data-view="howto">How to Play</button>
            </div>
          </div>
        </header>
        <div class="main">
          <section class="board-wrap">
            <div class="board"></div>
            <div class="info"></div>
            <section class="orders">
              <h2>Orders <small>New orders every day</small></h2>
              <div class="order-list"></div>
            </section>
            <section class="shop">
              <h2>Shop</h2>
              <div class="shop-items">
                <button class="btn shop-item expand"></button>
                <button class="btn shop-item bag-up"></button>
                <button class="btn shop-item build" data-building="barn"></button>
                <button class="btn shop-item build" data-building="greenhouse"></button>
              </div>
            </section>
          </section>
          <aside class="bag">
            <h2>Seed Bag <span class="count"></span></h2>
            <div class="bag-list"></div>
            <div class="bag-actions">
              <button class="btn plant-all">Plant all</button>
              <p class="hint">Drag a seed onto the soil, or click a seed and then a tile.</p>
            </div>
            <div class="barn" hidden>
              <h3>Barn <span class="barn-count"></span></h3>
              <div class="barn-slots"></div>
            </div>
            <div class="crate" title="Drag a plant or seed here to sell it">
              <b>Market crate</b>
              <span class="crate-text">Drag a plant here to sell it</span>
            </div>
            <button class="undo-sale" hidden></button>
            <div class="trophy-drop" hidden>Display in trophy garden</div>
          </aside>
        </div>
        <div class="toast"></div>
      </div>`;
    for (const name of ["stats", "board", "info", "bag", "count", "toast"]) {
      el[name] = root.querySelector(`.${name}`);
    }
    el.bagList = root.querySelector(".bag-list");
    el.plantAll = root.querySelector(".plant-all");
    el.bagUp = root.querySelector(".bag-up");
    el.expand = root.querySelector(".expand");
    el.crate = root.querySelector(".crate");
    el.crateText = root.querySelector(".crate-text");
    el.trophyDrop = root.querySelector(".trophy-drop");
    el.shop = root.querySelector(".shop");
    el.shopBtn = root.querySelector(".shop-btn");
    el.menuBtn = root.querySelector(".menu-btn");
    el.menu = root.querySelector(".menu");
    el.menuBtn.addEventListener("click", () => toggleMenu());
    el.menu.addEventListener("click", (e) => {
      const item = e.target.closest("[data-view]");
      if (!item) return;
      toggleMenu(false);
      Sfx.play("pick");
      send({ op: "open", view: item.dataset.view }); // each opens in its own window
    });
    document.addEventListener("pointerdown", (e) => {
      if (!e.target.closest(".menu-wrap")) toggleMenu(false);
    });
    el.shopBtn.addEventListener("click", () => {
      shopOpen = !shopOpen;
      Sfx.play("pick");
      drawMarket();
      if (shopOpen) el.shop.scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
    el.undoSale = root.querySelector(".undo-sale");
    el.orders = root.querySelector(".order-list");
    el.barn = root.querySelector(".barn");
    el.barnSlots = root.querySelector(".barn-slots");
    el.barnCount = root.querySelector(".barn-count");
    el.builds = [...root.querySelectorAll(".build")];
    for (const b of el.builds) b.addEventListener("click", () => send({ op: "build", building: b.dataset.building }));
    el.orders.addEventListener("click", (e) => {
      const fill = e.target.closest(".fill");
      if (fill) send({ op: "fill_order", order: Number(fill.dataset.order) });
    });
    el.barnSlots.addEventListener("pointerover", (e) => {
      if (drag) return;
      const item = e.target.closest(".barn-item");
      const p = item && state.barn[Number(item.dataset.slot)];
      setInfo(p ? describe(p[0], p[1]) : undefined);
    });

    el.plantAll.addEventListener("click", () => send({ op: "plant_all" }));
    el.bagUp.addEventListener("click", () => send({ op: "upgrade_bag" }));
    el.expand.addEventListener("click", () => send({ op: "expand" }));
    el.undoSale.addEventListener("click", () => send({ op: "undo_sale" }));
    document.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", cancelDrag);
    el.board.addEventListener("pointerover", onHover);
    el.board.addEventListener("pointerleave", () => setInfo());
  }

  // ---- rendering ----------------------------------------------------------

  function render(payload) {
    state = payload.state;
    settings = payload.settings || {};
    soundOn = settings.sound !== false;
    if (view !== "farm") {
      drawPage(); // almanac/settings/how-to windows just redraw
      return;
    }
    if (selectedSeed && !state.bag[selectedSeed]) selectedSeed = null;
    cancelDrag();
    drawStats();
    drawBoard();
    drawBag();
    drawBarn();
    drawOrders();
    drawMarket();
    setInfo();
    if (payload.event) playEvent(payload.event);
  }

  function drawStats() {
    const s = state.stats;
    const found = Object.values(state.almanac).reduce((a, b) => a + b, 0);
    const total = Object.keys(cat.species).length * cat.maxTier;
    const [from, to] = state.levelXp;
    const into = state.xp - from;
    el.stats.innerHTML =
      `<span class="lvl" title="Farmer level ${state.level}: ${into}/${to - from} XP to level ${state.level + 1}">` +
      `Lv <b>${state.level}</b><i class="xpbar"><u style="width:${(100 * into) / (to - from)}%"></u></i></span>` +
      `<span class="coins">Coins <b>${state.coins}</b></span>` +
      `<span>Seeds <b>${s.seeds_earned || 0}</b></span>` +
      `<span>Merges <b>${s.merges || 0}</b></span>` +
      `<span>Golden <b>${s.golden_crops || 0}</b></span>` +
      `<span>Almanac <b>${found}/${total}</b></span>`;
  }

  function drawBoard() {
    el.board.style.gridTemplateColumns = `repeat(${state.w}, var(--tile))`;
    el.board.innerHTML = "";
    for (let y = 0; y < state.h; y++) {
      for (let x = 0; x < state.w; x++) {
        const key = `${x},${y}`;
        const tile = document.createElement("div");
        tile.className = "tile" + ((x + y) % 2 ? " alt" : "");
        tile.dataset.key = key;
        const p = state.tiles[key];
        if (p) tile.appendChild(plantEl(p[0], p[1]));
        el.board.appendChild(tile);
      }
    }
  }

  function drawBag() {
    const entries = Object.entries(state.bag).sort((a, b) => {
      const ra = rarityRank(a[0]);
      const rb = rarityRank(b[0]);
      return rb - ra || cat.species[a[0]].name.localeCompare(cat.species[b[0]].name);
    });
    const total = entries.reduce((n, [, c]) => n + c, 0);
    const full = total >= state.bagCapacity;
    el.count.textContent = `${total}/${state.bagCapacity}`;
    el.bag.classList.toggle("full", full);
    el.count.title = full ? "Full: new seeds are sold automatically until you make room" : "";
    el.bagList.innerHTML = "";
    if (!entries.length) {
      el.bagList.innerHTML = `<div class="bag-empty">Empty. Review some cards to earn seeds!</div>`;
    }
    for (const [species, n] of entries) {
      const s = cat.species[species];
      const item = document.createElement("div");
      item.className = `bag-item r-${s.rarity}` + (species === selectedSeed ? " selected" : "");
      item.dataset.species = species;
      item.title = `${s.name} seed (${cat.rarities[s.rarity]})`;
      item.appendChild(spriteEl(species, 1));
      item.insertAdjacentHTML("beforeend", `<span class="name">${s.name}</span><span class="n">×${n}</span>`);
      el.bagList.appendChild(item);
    }
    const hasEmpty = Object.keys(state.tiles).length < state.w * state.h;
    el.plantAll.disabled = !total || !hasEmpty;
    const up = state.nextBagUpgrade;
    el.bagUp.hidden = !up;
    if (up) {
      const [capacity, cost] = up;
      el.bagUp.innerHTML = `<b>Bigger bag</b><span>${capacity} seeds</span><i>${cost} coins</i>`;
      el.bagUp.disabled = state.coins < cost;
      el.bagUp.title = state.coins < cost ? `You need ${cost - state.coins} more coins` : "";
    }
  }

  function drawBarn() {
    const slots = state.barnSlots;
    el.barn.hidden = !slots;
    if (!slots) return;
    el.barnCount.textContent = `${state.barn.length}/${slots}`;
    el.barnSlots.innerHTML = "";
    for (let i = 0; i < slots; i++) {
      const slot = document.createElement("div");
      slot.className = "barn-slot";
      const p = state.barn[i];
      if (p) {
        const item = plantEl(p[0], p[1]);
        item.classList.add("barn-item");
        item.dataset.slot = i;
        slot.appendChild(item);
      }
      el.barnSlots.appendChild(slot);
    }
  }

  // every plant on the farm and in the barn, as "species:tier" -> count
  function plantsOnHand() {
    const have = {};
    for (const [sp, tier] of [...Object.values(state.tiles), ...state.barn]) {
      have[`${sp}:${tier}`] = (have[`${sp}:${tier}`] || 0) + 1;
    }
    return have;
  }

  function drawOrders() {
    const have = plantsOnHand();
    el.orders.innerHTML = "";
    state.orders.forEach((o, i) => {
      const card = document.createElement("div");
      card.className = "order" + (o.done ? " done" : "");
      card.dataset.order = i;
      let ready = false;
      const lines = o.want
        .map(([sp, tier, count, got]) => {
          const left = count - got;
          if (left > 0 && have[`${sp}:${tier}`]) ready = true;
          const name = `${cat.species[sp].name} – ${cat.tierNames[tier]}`;
          return (
            `<li class="${left <= 0 ? "got" : ""}" title="${name}">` +
            `<span class="order-plant t${tier}"></span>` +
            `<span class="order-what"><b>${cat.species[sp].name}</b>` +
            `<small>${tier}. ${cat.tierNames[tier]}</small></span>` +
            `<span class="order-n">${got}/${count}</span></li>`
          );
        })
        .join("");
      const [coins, xp] = o.reward;
      card.innerHTML =
        `<b class="who">${o.who}</b><ul>${lines}</ul>` +
        (o.done
          ? `<span class="thanks">Done. Thank you!</span>`
          : `<div class="foot"><span class="reward">${coins} coins · ${xp} XP</span>` +
            `<button class="fill" data-order="${i}" ${ready ? "" : "disabled"} ` +
            `title="${ready ? "Hand over what the farm and barn have" : "Grow these plants, then drag them here"}">Deliver</button></div>`);
      // sprites go in after innerHTML so they keep their style
      card.querySelectorAll(".order-plant").forEach((slot, j) => {
        const [sp, tier] = o.want[j];
        slot.appendChild(spriteEl(sp, tier));
      });
      el.orders.appendChild(card);
    });
  }

  // a building's shop button: locked, buildable/upgradable, or gone at max
  function drawBuilding(btn) {
    const id = btn.dataset.building;
    const b = cat.buildings[id];
    const next = state.nextBuildings[id];
    const have = state.buildings[id] || 0;
    btn.hidden = !next;
    if (!next) return null;
    const [value, cost] = next;
    const what = id === "barn" ? `${value} plant slots` : `+${value}% Rare+ odds`;
    if (state.level < b.level) {
      btn.innerHTML = `<b>${b.name}</b><span>${what}</span><i>Unlocks at level ${b.level}</i>`;
      btn.disabled = true;
      btn.title = `Reach farmer level ${b.level} to build the ${b.name.toLowerCase()}`;
      return null;
    }
    btn.innerHTML = `<b>${have ? `${b.name} level ${have + 1}` : `Build ${b.name}`}</b><span>${what}</span><i>${cost} coins</i>`;
    btn.disabled = state.coins < cost;
    btn.title = state.coins < cost ? `You need ${cost - state.coins} more coins` : "";
    return next;
  }

  function drawMarket() {
    const next = state.nextExpansion;
    el.expand.hidden = !next;
    if (next) {
      const [size, cost] = next;
      el.expand.innerHTML = `<b>Bigger farm</b><span>${size}×${size} tiles</span><i>${cost} coins</i>`;
      el.expand.disabled = state.coins < cost;
      el.expand.title = state.coins < cost ? `You need ${cost - state.coins} more coins` : "";
    }
    const sale = state.lastSale;
    el.undoSale.hidden = !sale;
    if (sale) {
      el.undoSale.textContent = `↩ Undo sale: ${cat.species[sale.species].name} (${sale.coins} coins)`;
    }
    el.crateText.textContent = "Drag a plant here to sell it";
    // the shop only shows after its icon is clicked; with nothing left to
    // buy, the icon goes away too
    const buildable = el.builds.map(drawBuilding);
    const offers = [state.nextExpansion, state.nextBagUpgrade, ...buildable].filter(Boolean);
    const anything = offers.length || el.builds.some((b) => !b.hidden);
    el.shopBtn.hidden = !anything;
    el.shop.hidden = !shopOpen || !anything;
    el.shopBtn.classList.toggle("open", !el.shop.hidden);
    el.shopBtn.setAttribute("aria-expanded", String(!el.shop.hidden));
    const affordable = offers.some(([, cost]) => state.coins >= cost);
    el.shopBtn.classList.toggle("can-buy", affordable);
    el.shopBtn.title = affordable ? "Shop: you can afford an upgrade" : "Shop";
  }

  function toggleMenu(open = el.menu.hidden) {
    el.menu.hidden = !open;
    el.menuBtn.classList.toggle("open", open);
    el.menuBtn.setAttribute("aria-expanded", String(open));
  }

  function trophyTotal() {
    return Object.values(state.trophies).reduce((a, b) => a + b, 0);
  }

  function rarityRank(species) {
    return Object.keys(cat.rarities).indexOf(cat.species[species].rarity);
  }

  function setInfo(text) {
    el.info.textContent =
      text ||
      (selectedSeed
        ? `Click an empty tile to plant ${cat.species[selectedSeed].name}`
        : "Drag two identical plants together to merge them");
  }

  function onHover(e) {
    if (drag) return;
    const tile = e.target.closest(".tile");
    const p = tile && state.tiles[tile.dataset.key];
    setInfo(p ? describe(p[0], p[1]) : undefined);
  }

  // ---- pages: Almanac / Settings / How to play, each in its own window -----

  function buildPage() {
    const root = document.getElementById("farm-root");
    root.innerHTML = `<main class="page page-${view}"></main>`;
    el.page = root.querySelector(".page");
  }

  function drawPage() {
    const draw = { almanac: drawAlmanac, settings: drawSettings, howto: drawHowTo, garden: drawGarden }[view];
    if (!draw || !state) return;
    const scroll = window.scrollY; // keep the reader's place on live updates
    el.page.innerHTML = "";
    el.page.appendChild(draw());
    window.scrollTo(0, scroll);
  }

  // what one bonus is worth, in words; n is the current (or per-trophy) amount
  const TROPHY_BONUS_TEXT = {
    price_pct: (n) => `+${n}% sell price on everything`,
    bag_slots: (n) => `+${n} seed bag slots`,
    rare_odds_pct: (n) => `+${n}% odds of Rare and better seeds`,
    packet_seeds: (n) => `+${n} seed${n === 1 ? "" : "s"} in the daily packet`,
    bonus_seed_pct: (n) => `${n}% chance of a bonus seed per completed card`,
  };

  function trophyEl(species) {
    const t = document.createElement("button");
    t.className = "trophy";
    t.dataset.species = species;
    t.title = `Golden ${cat.species[species].name}: click to move it back to the farm`;
    t.appendChild(spriteEl(species, cat.maxTier));
    for (let i = 0; i < 3; i++) t.appendChild(html(`<span class="spark"></span>`));
    return t;
  }

  function drawGarden() {
    const total = trophyTotal();
    const [pairPer, pairCap] = cat.rules.trophyPair;
    const frag = html(`
      <p class="panel-lead">${total ? `${total} golden crop${total === 1 ? "" : "s"} on display.` : "Your trophy garden is empty."}
        Pick up a golden crop in the farm window and a <b>Display in trophy garden</b> strip appears under the Market crate: drop it there to display it instead of selling it.
        There's no limit to how many you can show. Click a trophy to move it back to the farm.</p>
      <div class="garden"></div>
      <p class="panel-note">Every trophy also gives new seeds of its own plant a ${pairPer}% chance to come as a pair (up to ${pairCap}%).</p>`);
    const garden = frag.querySelector(".garden");
    for (const [key, [rarity, per, cap]] of Object.entries(cat.rules.trophy)) {
      const now = state.trophyBonuses[key];
      const section = document.createElement("section");
      section.className = `shelf-section r-${rarity}`;
      section.appendChild(
        html(`<header class="shelf-head">
          <h3>${cat.rarities[rarity]} shelf</h3>
          <span class="shelf-bonus${now >= cap ? " maxed" : ""}">${now ? TROPHY_BONUS_TEXT[key](now) : "No bonus yet"}${now >= cap ? " (max)" : ""}</span>
          <small>Each trophy: ${TROPHY_BONUS_TEXT[key](per)}, up to ${cap}</small>
        </header>`),
      );
      const shelf = document.createElement("div");
      shelf.className = "shelf";
      const shown = cat.almanacOrder.filter((id) => cat.species[id].rarity === rarity && state.trophies[id]);
      if (!shown.length) {
        shelf.appendChild(html(`<div class="shelf-empty">No ${cat.rarities[rarity]} trophies yet</div>`));
      }
      for (const id of shown) {
        const group = document.createElement("div");
        group.className = "trophy-group";
        const row = document.createElement("div");
        row.className = "trophy-row";
        for (let i = 0; i < state.trophies[id]; i++) row.appendChild(trophyEl(id));
        group.appendChild(row);
        group.appendChild(
          html(`<small>${cat.species[id].name} ×${state.trophies[id]} · pairs ${state.pairChances[id] || 0}%</small>`),
        );
        shelf.appendChild(group);
      }
      section.appendChild(shelf);
      garden.appendChild(section);
    }
    garden.addEventListener("click", (e) => {
      const t = e.target.closest(".trophy");
      if (t) send({ op: "untrophy", species: t.dataset.species });
    });
    return frag;
  }

  function html(markup) {
    const t = document.createElement("template");
    t.innerHTML = markup.trim();
    return t.content;
  }

  function drawAlmanac() {
    const found = Object.values(state.almanac).reduce((a, b) => a + b, 0);
    const total = cat.almanacOrder.length * cat.maxTier;
    const frag = html(`
      <p class="panel-lead">Every plant and tier you've grown. ${found}/${total} discovered.
        Grow a golden crop to <b>master</b> a plant: a one-time coin bonus, it sells for ${cat.rules.masteryPriceBonusPct}% more from then on, and you can <b>trade up</b> its seeds: every ${cat.rules.tradeUpCost} become a seed of a plant you haven't mastered yet.</p>
      <div class="progress"><b style="width:${(100 * found) / total}%"></b></div>
      <div class="alm-head"><span></span>${Array.from({ length: cat.maxTier }, (_, i) =>
        `<span title="${cat.tierNames[i + 1]}">${i + 1}</span>`).join("")}</div>
      <div class="alm-rows"></div>`);
    const rows = frag.querySelector(".alm-rows");
    for (const id of cat.almanacOrder) {
      const sp = cat.species[id];
      const best = state.almanac[id] || 0;
      const row = document.createElement("div");
      const mastered = best >= cat.maxTier;
      row.className = `alm-row r-${sp.rarity}` + (best ? "" : " unknown") + (mastered ? " mastered" : "");
      row.appendChild(
        html(`<div class="alm-name"><b>${best ? sp.name : "???"}${mastered ? ' <i title="Mastered">★</i>' : ""}</b>` +
          `<small>${cat.rarities[sp.rarity]}${mastered ? ` · +${cat.rules.masteryPriceBonusPct}% price` : ""}</small>` +
          (mastered
            ? `<label class="toggle trade-up" title="New ${sp.name} seeds are traded instead of kept: every ${cat.rules.tradeUpCost} ${cat.rarities[sp.rarity]} seeds become one seed of a plant you haven't mastered yet">` +
              `<input type="checkbox" data-species="${id}" ${state.tradeUp.includes(id) ? "checked" : ""}> Trade up seeds` +
              (state.tradeUp.includes(id)
                ? ` <em>${state.tradeProgress[sp.rarity] || 0}/${cat.rules.tradeUpCost}</em>`
                : "") +
              `</label>`
            : "") +
          `</div>`),
      );
      for (let tier = 1; tier <= cat.maxTier; tier++) {
        const cell = document.createElement("div");
        const known = tier <= best;
        cell.className = `alm-cell t${tier}` + (known ? "" : " locked");
        cell.title = known
          ? `${sp.name} – ${cat.tierNames[tier]} · sells for ${price(id, tier)}`
          : `${cat.tierNames[tier]} – not grown yet`;
        cell.appendChild(spriteEl(id, tier));
        row.appendChild(cell);
      }
      rows.appendChild(row);
    }
    rows.addEventListener("change", (e) => {
      const input = e.target.closest("input[data-species]");
      if (!input) return;
      Sfx.play("pick");
      send({ op: "trade_up", species: input.dataset.species, value: input.checked });
    });
    return frag;
  }

  const SETTING_INFO = [
    ["auto_plant", "Auto-plant", "New seeds go straight onto a random empty tile instead of the Seed Bag."],
    ["sound", "Sound effects", "Retro blips in the farm window. Reviews always stay silent."],
    ["show_tooltips", "Review messages", "Show a short “🌱 seed” message in Anki after a rewarded review."],
    ["show_almanac_on_deck_list", "Almanac on deck list", "Show the Almanac panel under your decks."],
    ["min_answer_seconds", "Minimum answer time", "Answers faster than this earn nothing, so clicking through cards doesn't pay."],
  ];

  function drawSettings() {
    const frag = html(`<div class="settings"></div>`);
    const list = frag.querySelector(".settings");
    for (const [key, label, help] of SETTING_INFO) {
      const value = settings[key];
      const control =
        typeof value === "boolean"
          ? `<label class="toggle"><input type="checkbox" data-key="${key}" ${value ? "checked" : ""}></label>`
          : `<label class="num"><input type="number" data-key="${key}" min="0" max="10" step="0.5" value="${value}"> s</label>`;
      list.appendChild(
        html(`<div class="setting"><div><b>${label}</b><small>${help}</small></div>${control}</div>`),
      );
    }
    list.addEventListener("change", (e) => {
      const input = e.target.closest("input[data-key]");
      if (!input) return;
      const value = input.type === "checkbox" ? input.checked : Number(input.value);
      if (input.dataset.key === "sound") soundOn = value;
      Sfx.play("pick");
      setSetting(input.dataset.key, value);
    });
    list.appendChild(html(`<p class="panel-note">Settings are saved on this computer only.</p>`));
    return frag;
  }

  function setSetting(key, value) {
    send({ op: "setting", key, value });
  }

  function drawHowTo() {
    const r = cat.rules;
    const pct = (w) => `${w}%`;
    const tiers = Array.from({ length: cat.maxTier }, (_, i) => i + 1);
    const TIER_X = (tier) => r.tierMultipliers[tier];
    const frag = html(`
      <div class="howto">
        <h3>Earn seeds by studying</h3>
        <ul>
          <li>Every time you <b>complete a card</b> you get one random seed: a passed review, or a new card graduating from learning. Learning steps and relearning don't count yet — the seed comes when the card is done.</li>
          <li>The answer button doesn't matter. Again, Hard, Good and Easy are all worth the same, so play never pushes you to answer differently.</li>
          <li>Answers quicker than your <i>minimum answer time</i> (Settings, in the menu) earn nothing.</li>
          <li>Mature cards (interval of ${r.matureIvl}+ days) roll rarer seeds more often.</li>
          <li><b>Studying on your phone?</b> Those reviews earn seeds too. They're paid out here after you sync (up to ${r.catchUpDays} days back).</li>
          <li><b>Seed packet:</b> clear everything due in a deck (at least ${r.packetMinReviews} reviews in it today) for ${r.packetSize} bonus seeds, one of them ${r.packetRarity} or better. Once per deck per day, up to ${r.packetsPerDay} a day.</li>
          <li>Undo a review and its seed goes back. Answering the card again gives you <b>the same seed</b>, so there's no re-rolling for a rarer one.</li>
        </ul>
        <h3>Plant and merge</h3>
        <ul>
          <li>New seeds land in the <b>Seed Bag</b>. Drag one onto the soil, or click a seed and then a tile. <b>Plant all</b> fills every empty tile.</li>
          <li>The bag holds ${r.bagStart} seeds to begin with. While it's full, new seeds are <b>sold automatically</b> at the seed price, so nothing you earn is lost, but they're worth far more planted and merged. Upgrade it with coins: ${r.bagUpgrades.map(([c, p]) => `${c} seeds for ${p}`).join(", then ")}.</li>
          <li>Drag a plant onto an <b>identical</b> plant (same kind, same tier) to merge them into the next tier. Tiles you can merge onto glow gold while you drag.</li>
          <li>Drag onto an empty tile to move, or onto a different plant to swap. Seeds can be dragged back into the bag.</li>
        </ul>
        <div class="tier-strip"></div>
        <h3>Coins and the market</h3>
        <ul>
          <li>Drag a plant (or a seed from the bag) onto the <b>Market crate</b> to sell it. Hover over a plant to see its price. Dropped the wrong one? <b>Undo sale</b> buys it back.</li>
          <li>Every merge is worth it: a plant always sells for more than the two it was made from, and golden crops are worth ${TIER_X(cat.maxTier)}× a seed.</li>
          <li>Rarer plants are worth more. Base prices: ${Object.entries(r.basePrices).map(([k, v]) => `${cat.rarities[k]} ${v}`).join(", ")}.</li>
          <li>The first golden crop of each plant <b>masters</b> it: +${r.masteryBonus}× its base price in coins, and it sells for ${r.masteryPriceBonusPct}% more from then on.</li>
          <li>Once a plant is mastered you can switch on <b>Trade up seeds</b> for it in the Almanac. New seeds of that plant are then traded instead of filling your bag: every ${r.tradeUpCost} traded seeds of one rarity become a seed of a plant you <b>haven't mastered yet</b>, usually the same rarity, with a ${r.tradeUpNextRarityPct}% chance of the next rarity up. Seeds and plants you already have are kept.</li>
          <li>Click the <b>shop icon</b> in the farm's header to open the Shop (a gold dot on it means you can afford something). Spend coins there to <b>expand your farm</b>: ${r.expansions.map(([size, cost]) => `${size}×${size} for ${cost}`).join(", then ")}.</li>
        </ul>
        <h3>The trophy garden</h3>
        <ul>
          <li>Instead of selling a golden crop, put it on display: when you pick one up, a <b>Display in trophy garden</b> strip appears under the Market crate. Open the garden from the menu icon in the farm's header, or the Anki Farm menu. You can show as many as you like, including several of the same plant, and take them back whenever you want.</li>
          <li>Each trophy gives a small permanent bonus that depends on its rarity:
            ${Object.entries(r.trophy).map(([key, [rarity, per, cap]]) =>
              `<br>${cat.rarities[rarity]}: ${TROPHY_BONUS_TEXT[key](per)} (up to ${cap})`).join("")}</li>
          <li>Every trophy also gives new seeds of <b>its own plant</b> a ${r.trophyPair[0]}% chance to come as a pair (up to ${r.trophyPair[1]}%).</li>
        </ul>
        <h3>Orders and farmer level</h3>
        <ul>
          <li>Villagers post <b>orders</b> under the farm, asking for plants of a certain tier. Drag a matching plant onto an order to hand it over, or press <b>Deliver</b> to hand over everything the farm and barn already have. You can fill an order bit by bit.</li>
          <li>A finished order pays ${r.orderCoinFactor}× what its plants would sell for, plus ${r.orderXpPerTier} XP for every tier asked for. New orders arrive every day, and unfinished ones leave with the day, so there's never anything to lose.</li>
          <li>Every merge gives XP too: one less than the tier it makes (a sprout 1, a golden crop ${cat.maxTier - 1}). Level <i>L</i> takes ${r.xpPerLevel}×<i>L</i> XP to finish, and each new level pays ${r.levelUpCoins}× its number in coins.</li>
          <li>Higher levels bring more orders a day (${r.orderSlots.map(([lvl, n]) => `${n} from level ${lvl}`).join(", ")}), bigger requests, and new buildings.</li>
        </ul>
        <h3>Buildings</h3>
        <ul>
          ${Object.entries(cat.buildings).map(([id, b]) => `<li><b>${b.name}</b> (from level ${b.level}): ${
            id === "barn"
              ? "storage off the board. Drag a plant into it to keep it safe, and drag it back onto the soil (or onto an order, the crate or the trophy strip) when you need it"
              : "better odds of Rare and better seeds, on top of any trophies"
          }. ${b.levels.map(([v, cost], i) => `Level ${i + 1}: ${id === "barn" ? `${v} slots` : `+${v}%`} for ${cost}`).join(", ")}.</li>`).join("")}
          <li>Buy them in the <b>Shop</b>, like the farm and bag upgrades.</li>
        </ul>
        <h3>Rarity</h3>
        <div class="rarity-list"></div>
        <h3>The Almanac</h3>
        <p>Every plant and tier you grow is recorded in the Almanac (the menu icon in the farm's header, the Anki Farm menu, or the panel under your decks). Can you grow a golden crop of every kind?</p>
      </div>`);
    const strip = frag.querySelector(".tier-strip");
    for (const tier of tiers) {
      const item = document.createElement("div");
      item.className = `tier-step t${tier}`;
      item.appendChild(spriteEl("wheat", tier));
      item.appendChild(html(`<small>${tier}. ${cat.tierNames[tier]}</small>`));
      strip.appendChild(item);
    }
    const rl = frag.querySelector(".rarity-list");
    for (const [rarity, weight] of Object.entries(r.dropWeights)) {
      const names = cat.almanacOrder
        .filter((id) => cat.species[id].rarity === rarity)
        .map((id) => (state.almanac[id] ? cat.species[id].name : "???"))
        .join(", ");
      rl.appendChild(
        html(`<div class="rarity r-${rarity}"><b>${cat.rarities[rarity]}</b><span>${pct(weight)}</span><small>${names}</small></div>`),
      );
    }
    return frag;
  }

  // ---- events from Python -------------------------------------------------

  function playEvent(ev) {
    const tileEl = ev.tile && el.board.querySelector(`[data-key="${ev.tile}"] .plant`);
    if (ev.kind === "merge" && tileEl) {
      tileEl.classList.add("pop");
      burst(tileEl.parentElement, ev.new ? 14 : 8);
      const p = state.tiles[ev.tile];
      if (p) {
        setInfo(describe(p[0], p[1]));
        if (p[1] === cat.maxTier) {
          Sfx.play("golden");
          const name = cat.species[p[0]].name;
          toast(
            ev.mastered
              ? `${name} mastered! +${ev.coins} coins, and it sells for ${cat.rules.masteryPriceBonusPct}% more`
              : `Golden ${name}!`,
            true,
          );
        } else {
          Sfx.play("merge", p[1]);
          if (ev.new) {
            Sfx.play("discover");
            toast(`New in the almanac: ${cat.species[p[0]].name} – ${cat.tierNames[p[1]]}!`);
          }
        }
      }
    } else if (ev.kind === "plant" || ev.kind === "move" || ev.kind === "swap") {
      if (tileEl) tileEl.classList.add("plant-in");
      Sfx.play(ev.kind);
    } else if (ev.kind === "reward") {
      const s = cat.species[ev.species];
      if (ev.trade && ev.trade.gave) {
        const got = cat.species[ev.trade.gave];
        Sfx.play("discover");
        toast(`Traded up: ${ev.trade.cost} ${cat.rarities[ev.trade.rarity]} seeds → ${got.name} seed (${cat.rarities[got.rarity]})`, true);
        const gotTile = ev.trade.gave_tile && el.board.querySelector(`[data-key="${ev.trade.gave_tile}"] .plant`);
        if (gotTile) gotTile.classList.add("plant-in");
        else flashBag([ev.trade.gave]);
        return;
      }
      if (ev.trade) {
        Sfx.play("pick");
        toast(`${s.name} seed traded up (${ev.trade.progress}/${ev.trade.cost})`);
        return;
      }
      if (ev.sold) {
        Sfx.play("coin");
        toast(`Seed bag full: sold ${s.name} seed for ${ev.sold} coin${ev.sold === 1 ? "" : "s"}`);
        coinPop();
        return;
      }
      Sfx.play("reward");
      const bonus = ev.bonus || [];
      toast(
        bonus.length
          ? `+1 ${s.name} seed, and a trophy bonus: ${bonus.map((b) => cat.species[b].name).join(", ")}`
          : `+1 ${s.name} seed`,
        bonus.length > 0,
      );
      flashBag(bonus);
      if (tileEl) tileEl.classList.add("plant-in");
      flashBag(ev.tile ? [] : [ev.species]);
    } else if (ev.kind === "packet") {
      Sfx.play("packet");
      const names = ev.species.map((sp) => cat.species[sp].name).join(", ");
      toast(`Deck cleared! Seed packet: ${names}`, true);
      flashBag(ev.species);
    } else if (ev.kind === "catch_up") {
      Sfx.play("packet");
      const n = ev.species.length;
      toast(
        `+${n} seed${n === 1 ? "" : "s"} from your other devices` +
          (ev.sold ? ` (some sold automatically for ${ev.sold} coins)` : ""),
        true,
      );
      flashBag(ev.species);
    } else if (ev.kind === "plant_all" && ev.count) {
      Sfx.play("plant");
      el.board.querySelectorAll(".plant.t1").forEach((p) => p.classList.add("plant-in"));
    } else if (ev.kind === "to_bag") {
      Sfx.play("move");
    } else if (ev.kind === "sell") {
      Sfx.play("coin");
      toast(`Sold ${cat.species[ev.species].name} for ${ev.coins} coins`);
      coinPop();
    } else if (ev.kind === "unsell") {
      Sfx.play("plant");
      if (tileEl) tileEl.classList.add("plant-in");
      toast(`Sale undone (−${ev.coins} coins)`);
    } else if (ev.kind === "trophy") {
      Sfx.play("golden");
      toast(`Golden ${cat.species[ev.species].name} is on display in the trophy garden`, true);
    } else if (ev.kind === "untrophy") {
      Sfx.play("plant");
      if (tileEl) tileEl.classList.add("plant-in");
    } else if (ev.kind === "bag_upgrade") {
      Sfx.play("expand");
      toast(`Your seed bag now holds ${ev.capacity} seeds!`, true);
    } else if (ev.kind === "expand") {
      Sfx.play("expand");
      toast(`Your farm is now ${ev.size}×${ev.size}!`, true);
      for (const tile of el.board.children) {
        const [x, y] = tile.dataset.key.split(",").map(Number);
        if (x === ev.size - 1 || y === ev.size - 1) tile.animate([{ opacity: 0 }, { opacity: 1 }], 500);
      }
    } else if (ev.kind === "deliver") {
      const card = el.orders.children[ev.order];
      if (ev.done) {
        Sfx.play("packet");
        toast(`${state.orders[ev.order].who}'s order is done! +${ev.coins} coins, +${ev.xp} XP`, true);
        coinPop();
        if (card) burst(card, 14);
      } else {
        Sfx.play("coin");
        if (card) card.animate([{ background: "var(--gold)" }, { background: "" }], 500);
      }
    } else if (ev.kind === "build") {
      Sfx.play("expand");
      const b = cat.buildings[ev.building];
      const what = ev.building === "barn" ? `${ev.value} plant slots` : `+${ev.value}% odds of Rare and better seeds`;
      toast(ev.building_level === 1 ? `You built the ${b.name}: ${what}!` : `${b.name} upgraded: ${what}!`, true);
    } else if (ev.kind === "store") {
      Sfx.play("move");
      const slot = el.barnSlots.children[ev.slot];
      if (slot && slot.firstChild) slot.firstChild.classList.add("plant-in");
    } else if (ev.kind === "error") {
      Sfx.play("error");
    }
    if (ev.level) levelUp(ev);
  }

  // shown after the move's own message, so neither hides the other
  function levelUp(ev) {
    setTimeout(() => {
      Sfx.play("expand");
      const unlocked = ev.unlocks && ev.unlocks.length ? ` Unlocked: ${ev.unlocks.join(", ")}.` : "";
      toast(`Farmer level ${ev.level}! +${ev.level_coins} coins.${unlocked}`, true);
      const lvl = el.stats.querySelector(".lvl");
      if (lvl) lvl.animate([{ transform: "scale(1.3)" }, { transform: "scale(1)" }], 500);
    }, ev.kind === "xp" ? 0 : 1300);
  }

  function flashBag(species) {
    for (const sp of new Set(species)) {
      const item = el.bagList.querySelector(`[data-species="${sp}"]`);
      if (item) item.animate([{ background: "var(--gold)" }, { background: "transparent" }], 700);
    }
  }

  function coinPop() {
    const c = el.stats.querySelector(".coins b");
    if (c) c.animate([{ transform: "scale(1.6)", color: "#fff" }, { transform: "scale(1)" }], 400);
    el.crate.animate([{ background: "var(--gold)" }, { background: "" }], 500);
  }

  function burst(tile, n) {
    const colors = ["#e2b53c", "#fff6e0", "#6aa84f", "#f2d27a"];
    for (let i = 0; i < n; i++) {
      const d = document.createElement("span");
      d.className = "particle";
      const angle = (Math.PI * 2 * i) / n + Math.random() * 0.4;
      const dist = 26 + Math.random() * 18;
      d.style.setProperty("--dx", `${Math.round(Math.cos(angle) * dist)}px`);
      d.style.setProperty("--dy", `${Math.round(Math.sin(angle) * dist)}px`);
      d.style.setProperty("--c", colors[i % colors.length]);
      tile.appendChild(d);
      setTimeout(() => d.remove(), 600);
    }
  }

  let toastTimer = null;
  function toast(text, big = false) {
    el.toast.textContent = text;
    el.toast.classList.toggle("big", big);
    el.toast.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.toast.classList.remove("show"), big ? 3200 : 1800);
  }

  // ---- input: click and drag ----------------------------------------------

  function onPointerDown(e) {
    if (e.button !== 0 || !state) return;
    const plant = e.target.closest(".plant");
    const item = e.target.closest(".bag-item");
    const tile = e.target.closest(".tile");
    const stored = e.target.closest(".barn-item");
    if (stored) {
      const slot = Number(stored.dataset.slot);
      const [species, tier] = state.barn[slot];
      press = { from: "barn", slot, species, tier, source: stored, x: e.clientX, y: e.clientY };
    } else if (plant && tile) {
      const [species, tier] = state.tiles[tile.dataset.key];
      press = { from: "tile", key: tile.dataset.key, species, tier, source: plant, x: e.clientX, y: e.clientY };
    } else if (item) {
      press = { from: "bag", species: item.dataset.species, tier: 1, source: item, x: e.clientX, y: e.clientY };
    } else if (tile) {
      press = { from: "empty", key: tile.dataset.key, x: e.clientX, y: e.clientY };
    } else {
      press = null;
      return;
    }
    e.preventDefault();
  }

  function onPointerMove(e) {
    if (press && !drag && press.from !== "empty") {
      if (Math.hypot(e.clientX - press.x, e.clientY - press.y) > 5) startDrag(press);
    }
    if (!drag) return;
    drag.ghost.style.left = `${e.clientX}px`;
    drag.ghost.style.top = `${e.clientY}px`;
    const target = document.elementFromPoint(e.clientX, e.clientY);
    const tile = target && target.closest(".tile");
    if (tile !== drag.hover) {
      if (drag.hover) drag.hover.classList.remove("hover");
      if (tile) tile.classList.add("hover");
      drag.hover = tile;
    }
    const overCrate = !!(target && target.closest(".crate"));
    el.crate.classList.toggle("drop-target", overCrate);
    el.crateText.textContent = overCrate
      ? `Sell for ${price(drag.species, drag.tier)} coins`
      : `${cat.species[drag.species].name} sells for ${price(drag.species, drag.tier)}`;
    const overTrophy = !!(target && target.closest(".trophy-drop"));
    el.trophyDrop.classList.toggle("drop-target", overTrophy);
    const order = target && target.closest(".order.can-take");
    for (const o of el.orders.children) o.classList.toggle("drop-target", o === order);
    const overBarn = !!(target && target.closest(".barn.armed"));
    el.barn.classList.toggle("drop-target", overBarn);
    const overBag =
      !overCrate && !overTrophy && !overBarn && drag.from === "tile" && drag.tier === 1 && target && target.closest(".bag");
    el.bag.classList.toggle("drop-target", !!overBag);
  }

  // orders that still need this plant
  function ordersWanting(species, tier) {
    return state.orders
      .map((o, i) => (!o.done && o.want.some(([sp, t, n, got]) => sp === species && t === tier && got < n) ? i : -1))
      .filter((i) => i >= 0);
  }

  function startDrag(p) {
    drag = { ...p, hover: null };
    press = null;
    selectedSeed = null;
    p.source.classList.add("dragging");
    const ghost = document.createElement("div");
    ghost.className = `ghost t${p.tier}`;
    ghost.appendChild(spriteEl(p.species, p.tier));
    ghost.style.left = `${p.x}px`;
    ghost.style.top = `${p.y}px`;
    document.body.appendChild(ghost);
    drag.ghost = ghost;
    Sfx.play("pick");
    el.crate.classList.add("armed");
    // the trophy garden strip only shows up while a golden crop is in hand
    el.trophyDrop.hidden = !(p.from !== "bag" && p.tier === cat.maxTier);
    const wanting = p.from === "bag" ? [] : ordersWanting(p.species, p.tier);
    for (const i of wanting) el.orders.children[i].classList.add("can-take");
    el.barn.classList.toggle("armed", p.from === "tile" && state.barn.length < state.barnSlots);
    // highlight where this can go
    for (const tile of el.board.children) {
      const t = state.tiles[tile.dataset.key];
      if (tile.dataset.key === p.key) continue;
      if (t && t[0] === p.species && t[1] === p.tier && p.tier < cat.maxTier) tile.classList.add("can-merge");
      else if (!t) tile.classList.add("can-drop");
    }
    setInfo(describe(p.species, p.tier));
  }

  function onPointerUp(e) {
    if (drag) {
      const target = document.elementFromPoint(e.clientX, e.clientY);
      const tile = target && target.closest(".tile");
      const overCrate = target && target.closest(".crate");
      const overTrophy = target && target.closest(".trophy-drop");
      const overBag = target && target.closest(".bag");
      const overOrder = target && target.closest(".order.can-take");
      const overBarn = target && target.closest(".barn.armed");
      const d = drag;
      cancelDrag();
      // where the plant comes from: a tile or a barn slot
      const src = d.from === "barn" ? { barn: d.slot } : { tile: d.key };
      if (overTrophy) {
        send({ op: "trophy", ...src });
      } else if (overCrate) {
        send(d.from === "bag" ? { op: "sell", species: d.species } : { op: "sell", ...src });
      } else if (overOrder) {
        send({ op: "deliver", order: Number(overOrder.dataset.order), ...src });
      } else if (tile && d.from === "barn") {
        send({ op: "from_barn", barn: d.slot, tile: tile.dataset.key });
      } else if (overBarn && d.from === "tile") {
        send({ op: "store", tile: d.key });
      } else if (tile && d.from === "tile" && tile.dataset.key !== d.key) {
        send({ op: "move", src: d.key, dst: tile.dataset.key });
      } else if (tile && d.from === "bag") {
        send({ op: "plant", species: d.species, tile: tile.dataset.key });
      } else if (overBag && d.from === "tile" && d.tier === 1) {
        send({ op: "to_bag", tile: d.key });
      }
      return;
    }
    if (!press) return;
    const p = press;
    press = null;
    // plain click
    if (p.from === "bag") {
      selectedSeed = selectedSeed === p.species ? null : p.species;
      drawBag();
      setInfo();
    } else if (selectedSeed && (p.from === "empty" || (p.species === selectedSeed && p.tier === 1))) {
      send({ op: "plant", species: selectedSeed, tile: p.key });
    }
  }

  function cancelDrag() {
    press = null;
    if (!drag) return;
    drag.ghost.remove();
    drag.source.classList.remove("dragging");
    el.bag.classList.remove("drop-target");
    el.crate.classList.remove("drop-target", "armed");
    el.crateText.textContent = "Drag a plant here to sell it";
    el.trophyDrop.classList.remove("drop-target");
    el.trophyDrop.hidden = true;
    el.barn.classList.remove("armed", "drop-target");
    for (const o of el.orders.children) o.classList.remove("can-take", "drop-target");
    for (const tile of el.board.children) tile.classList.remove("hover", "can-merge", "can-drop");
    drag = null;
  }

  function send(msg) {
    pycmd("farm:" + JSON.stringify(msg));
  }

  // ---- public API ---------------------------------------------------------

  window.AnkiFarm = {
    init(catalog, page = "farm") {
      cat = catalog;
      view = page;
      document.body.classList.add(view === "farm" ? "mode-farm" : "mode-page");
      if (view === "farm") build();
      else buildPage();
    },
    render,
  };
})();
