/* Album del Callejón: las dos pantallas usan los mismos nombres, cartas y controles. */
(function (root) {
  "use strict";
  const catalog = [
    ["🐕","Vela de regreso","El cachorro de la nariz manchada sigue el camino de cera."],
    ["🧵","Hilo de niebla","Un perrito de cejas blancas teje niebla al correr."],
    ["🦉","Pluma de medianoche","Un tecolote adormilado todavía tiene tinta en el ala."],
    ["🗝️","Llave del ático","El guardián de la llave se pisa la capita."],
    ["🫖","Tetera susurrante","El vapor le riza un bigote al perrito que escucha."],
    ["🌿","Hoja de cristal","Un ajolote resguarda una carta bajo su hoja."],
    ["🐇","Brújula lunar","Las orejas del conejo encuentran la luna antes que la brújula."],
    ["🦋","Polilla de plata","La polilla ha robado un píxel de la maquinita."],
    ["🐈‍⬛","Espejo del eco","El reflejo del gato ya salió al escenario."],
    ["⌛","Arena de aurora","Una mantarraya recoge los granos del tiempo."],
    ["🚂","Orbe de los sueños","Un hurón conduce el tren que sale de una canica."],
    ["🏮","Farol de la llama eterna","Los tres perritos custodian la cerradura de luna."],
    ["🐭","Ficha del último intento","Un ratoncito empuja una moneda mayor que él."],
    ["🐸","Casete del lado secreto","La ranita espera el taxi que viene por la cinta."],
    ["🐿️","Guante del trueno","La ardilla enciende el cine con su último rayo."],
    ["📻","Antena de bolsillo","Un cachorro extraterrestre recibe el correo de la luna."],
    ["🦝","Máscara del doble","Un mapache busca a su sombra justiciera."],
    ["🐥","Núcleo del coloso","Un pollito de porcelana despierta al gigante."],
    ["🐉","Cartucho del jefe final","Al dragoncito solo le falta sacar la cola del cartucho."],
    ["🐋","Proyector de los mil mundos","Una ballenita atraviesa la pantalla para probar una palomita."]
  ];
  const sets = [
    ["Los guardianes del farol","Una llave de luna abre el farol que custodian los tres perros.",[1,2,4,5,12]],
    ["El correo de la luna","Sigue el sobre azul de una pata a la siguiente.",[3,6,7,11,16]],
    ["La última ficha","En la maquinita falta un píxel. Algo está escapando por él.",[8,13,14,17,19]],
    ["Función de medianoche","Un boleto dorado conecta las aventuras del viejo cine.",[9,10,15,18,20]]
  ];
  const artwork = {
    "01-normal": "ilustraciones/cartas/01-normal.webp",
    "01-cromatica": "ilustraciones/cartas/01-cromatica.webp",
    "02-normal": "ilustraciones/cartas/02-normal.webp",
    "02-cromatica": "ilustraciones/cartas/02-cromatica.webp",
    "03-normal": "ilustraciones/cartas/03-normal.webp",
    "03-cromatica": "ilustraciones/cartas/03-cromatica.webp",
    "04-normal": "ilustraciones/cartas/04-normal.webp",
    "04-cromatica": "ilustraciones/cartas/04-cromatica.webp",
    "05-normal": "ilustraciones/cartas/05-normal.webp",
    "05-cromatica": "ilustraciones/cartas/05-cromatica.webp",
    "12-normal": "ilustraciones/cartas/12-normal.webp",
    "12-cromatica": "ilustraciones/cartas/12-cromatica.webp"
  };
  const rarities = ["Común", "Rara", "Épica", "Legendaria", "Mítica"];
  const prices = [5, 15, 35, 80, 240];
  let selectedSet = 0, selectedFinish = 0;
  let tiltEnabled = false; // Un permiso por sesión; solamente la carta abierta escucha el sensor.
  function node(tag, text, style) {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (style) item.className = style;
    return item;
  }
  function action(text, run, label) {
    const button = node("button", text, "album-action");
    button.type = "button";
    if (label) button.setAttribute("aria-label", label);
    button.addEventListener("click", () => run());
    return button;
  }
  function dateText(iso) {
    const day = new Date(iso + "T12:00:00Z");
    return day.toLocaleDateString("es-MX", {day:"numeric", month:"short", year:"numeric", timeZone:"UTC"});
  }
  function progressText(album) {
    return album.opened[album.today] ? "Ya abriste el sobre de hoy." : album.progress + " de 3 tareas distintas completas hoy";
  }
  function opening(album, day) {
    return {day, collected:album.cards.map(card => card.count > 0)};
  }
  function packStatus(album, openAlbum) {
    const box = node("section", null, "album-pack");
    const seal = node("span", "✉", "album-seal");
    seal.setAttribute("aria-hidden", "true");
    const text = node("div");
    text.append(node("h3", "Sobre del día"), node("p", progressText(album)));
    if (album.ready.length) text.append(node("strong", album.ready.length === 1 ? "Tienes un sobre por abrir" : album.ready.length + " sobres por abrir"));
    box.append(seal, text, action("Ver mi álbum", openAlbum));
    return box;
  }
  const finishes = ["Normal", "Cromática"];
  function printInfo(index, card) {
    const id = index % catalog.length + 1;
    const finish = Math.floor(index / catalog.length);
    const [icon, name, scene] = catalog[id - 1];
    const key = String(id).padStart(2, "0") + (finish ? "-cromatica" : "-normal");
    return {id, icon, name, scene, finish, tier:Math.max(0, prices.indexOf(card.price)), image:artwork[key]};
  }
  function surface(info, known) {
    const frame = node("span", null, "album-surface" + (info.finish ? " chrome-print" : ""));
    if (known && info.image) {
      const img = node("img");
      img.alt = "";
      img.decoding = "async";
      img.src = info.image;
      frame.append(img);
    } else {
      frame.append(node("span", known ? info.icon : "✧", "album-symbol"));
    }
    frame.setAttribute("aria-hidden", "true");
    return frame;
  }

  function paintTilt(frame, x, y) {
    x = Math.max(-1, Math.min(1, x));
    y = Math.max(-1, Math.min(1, y));
    frame.style.setProperty("--rx", (-y * 9).toFixed(1) + "deg");
    frame.style.setProperty("--ry", (x * 11).toFixed(1) + "deg");
    frame.style.setProperty("--light-x", (50 + x * 44).toFixed(1) + "%");
    frame.style.setProperty("--light-y", (50 + y * 44).toFixed(1) + "%");
    frame.classList.toggle("lit", Boolean(x || y));
  }
  function followPointer(area, frame, reduced) {
    area.addEventListener("pointermove", event => {
      if (reduced?.matches) return;
      const box = area.getBoundingClientRect();
      if (box.width && box.height) paintTilt(frame, (event.clientX - box.left) * 2 / box.width - 1,
        (event.clientY - box.top) * 2 / box.height - 1);
    });
    const rest = () => paintTilt(frame, 0, 0);
    ["pointerleave", "pointercancel", "pointerup"].forEach(type => area.addEventListener(type, rest));
  }

  function inspectCard(info, card) {
    const dialog = node("dialog", null, "album-inspect");
    dialog.setAttribute("aria-label", info.name + " · " + finishes[info.finish]);
    const head = node("div", null, "album-inspect-head");
    const close = action("Cerrar", () => dialog.close());
    head.append(node("span", sets.find(set => set[2].includes(info.id))[0]), close);
    const stage = node("div", null, "album-stage");
    const frame = surface(info, true);
    stage.append(frame);
    const meta = node("p", finishes[info.finish] + " · " + rarities[info.tier] + " · " + card.price + " monedas por repetida", "album-caption");
    dialog.append(head, stage, node("h3", info.name), meta, node("p", info.scene, "album-story"));
    const reduced = root.matchMedia?.("(prefers-reduced-motion: reduce)");
    followPointer(stage, frame, reduced);
    if (root.DeviceOrientationEvent && !reduced?.matches) {
      const hint = node("p", "", "album-caption");
      hint.setAttribute("role", "status");
      let baseline, active = false;
      function orient(event) {
        if (document.hidden || reduced?.matches || !Number.isFinite(event.beta) || !Number.isFinite(event.gamma)) return;
        const angle = (root.screen?.orientation?.angle ?? root.orientation ?? 0) * Math.PI / 180;
        if (!baseline || baseline.angle !== angle) baseline = {beta:event.beta, gamma:event.gamma, angle};
        const dx = ((event.gamma - baseline.gamma + 540) % 360 - 180) / 22;
        const dy = ((event.beta - baseline.beta + 540) % 360 - 180) / 22;
        paintTilt(frame, dx * Math.cos(angle) + dy * Math.sin(angle), dy * Math.cos(angle) - dx * Math.sin(angle));
      }
      function stop() {
        active = false;
        baseline = null;
        root.removeEventListener("deviceorientation", orient);
        paintTilt(frame, 0, 0);
      }
      function start() {
        active = true;
        tiltEnabled = true;
        root.addEventListener("deviceorientation", orient);
        toggle.textContent = "Desactivar inclinación";
        toggle.setAttribute("aria-pressed", "true");
        hint.textContent = "Inclina el celular o desliza el dedo sobre la carta.";
      }
      const toggle = action("Activar inclinación", async () => {
        if (active) {
          tiltEnabled = false;
          stop();
          toggle.textContent = "Activar inclinación";
          toggle.setAttribute("aria-pressed", "false");
          hint.textContent = "";
          return;
        }
        toggle.disabled = true;
        try {
          const sensor = root.DeviceOrientationEvent;
          if (sensor.requestPermission && await sensor.requestPermission() !== "granted") {
            hint.textContent = "Puedes mover el reflejo deslizando el dedo sobre la carta.";
            return;
          }
          if (!dialog.open || reduced?.matches) return;
          start();
        } catch {
          hint.textContent = "Puedes mover el reflejo deslizando el dedo sobre la carta.";
        } finally {
          toggle.disabled = false;
        }
      });
      toggle.setAttribute("aria-pressed", "false");
      dialog.append(toggle, hint);
      if (tiltEnabled) start();
      dialog.addEventListener("close", stop, {once:true});
    }
    dialog.addEventListener("click", event => { if (event.target === dialog) {
      const box = dialog.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
    } });
    dialog.addEventListener("close", () => dialog.remove(), {once:true});
    document.body.append(dialog);
    dialog.showModal();
  }

  function cardTile(index, data, visible) {
    const info = printInfo(index, data);
    const tile = node("li", null, "album-card tier-" + info.tier + (visible ? "" : " locked"));
    const frame = surface(info, visible);
    if (visible) {
      const inspect = action("", () => inspectCard(info, data), "Ver " + info.name + " · " + finishes[info.finish]);
      inspect.className = "album-inspect-button";
      inspect.append(frame);
      followPointer(inspect, frame, root.matchMedia?.("(prefers-reduced-motion: reduce)"));
      tile.append(inspect);
    } else tile.append(frame);
    const number = String(info.id).padStart(2, "0");
    tile.append(node("span", "N.º " + number + " · " + finishes[info.finish], "album-number"),
      node("strong", visible ? info.name : "Por descubrir"),
      node("small", rarities[info.tier] + (data.count > 1 ? " · ×" + data.count : "")));
    return tile;
  }
  function albumPage(album, revealed, openPack) {
    const box = node("section", null, "album-page"), known = album.cards.filter(card => card.count > 0).length;
    box.append(node("h3", "Álbum del Callejón"), node("p", known + " de " + catalog.length * 2 + " versiones descubiertas", "album-caption"));
    const pack = node("div", null, "album-pack");
    const body = node("div");
    body.append(node("strong", album.ready.length ? "Sobres por abrir · " + album.ready.length : "Sobre del día"),
      node("p", album.ready.length ? "Sobre del " + dateText(album.ready[0]) : progressText(album)));
    pack.append(body);
    if (album.ready.length) {
      const day = album.ready[0];
      pack.append(action("Abrir sobre", () => openPack(day), "Abrir sobre del " + dateText(day)));
    }
    box.append(pack);
    if (revealed && album.opened[revealed.day]) {
      const result = node("section", null, "album-reveal");
      result.setAttribute("aria-live", "polite");
      result.append(node("h4", "Las tres cartas de tu sobre"));
      const list = node("ul", null, "album-grid");
      const collected = revealed.collected.slice();
      album.opened[revealed.day].forEach(i => {
        const tile = cardTile(i, album.cards[i], true);
        tile.append(node("small", collected[i] ? "Repetida" : "Nueva en tu álbum", "album-result"));
        collected[i] = true;
        list.append(tile);
      });
      result.append(list);
      box.append(result);
    }
    const controls = node("div", null, "album-controls");
    const label = node("label", "Set del álbum", "album-set-label");
    const picker = node("select");
    sets.forEach(([name], i) => {
      const opt = node("option", name);
      opt.value = String(i);
      picker.append(opt);
    });
    picker.value = String(selectedSet);
    label.append(picker);
    const tabs = node("div", null, "album-finishes");
    tabs.setAttribute("role", "group");
    tabs.setAttribute("aria-label", "Versión de las cartas");
    const variants = ["Normales", "Cromáticas"].map((text, i) => {
      const button = action(text, () => { selectedFinish = i; paintSet(); });
      tabs.append(button);
      return button;
    });
    controls.append(label, tabs);
    const story = node("p", "", "album-caption");
    const count = node("p", "", "album-set-count");
    count.setAttribute("aria-live", "polite");
    const grid = node("ul", null, "album-grid");
    function paintSet() {
      const [name, clue, ids] = sets[selectedSet];
      const indexes = ids.map(id => id - 1 + selectedFinish * catalog.length);
      const owned = indexes.filter(i => album.cards[i]?.count > 0).length;
      variants.forEach((b, i) => b.setAttribute("aria-pressed", String(i === selectedFinish)));
      story.textContent = clue;
      count.textContent = owned + " de 5 " + (selectedFinish ? "cromáticas" : "normales");
      grid.setAttribute("aria-label", name + " · " + finishes[selectedFinish]);
      grid.replaceChildren(...indexes.map(i => {
        const card = album.cards[i] || {count:0, price:0};
        return cardTile(i, card, card.count > 0);
      }));
    }
    picker.addEventListener("change", () => { selectedSet = Number(picker.value); paintSet(); });
    paintSet();
    box.append(controls, story, count, grid);
    return box;
  }
  function shop(album, sellCopy) {
    const box = node("section", null, "album-sales");
    box.append(node("h3", "Vender repetidas"));
    if (!album.cards.some(card => card.sell)) {
      box.append(node("p", "Cuando te salga una carta repetida, aquí podrás vender una copia.", "album-caption"));
    }
    album.cards.forEach((card, i) => {
      if (!card.sell) return;
      const row = node("div", null, "album-sale");
      const info = node("div");
      const print = printInfo(i, card);
      const title = print.name + " · " + finishes[print.finish];
      info.append(node("strong", print.icon + " " + title), node("p", (card.count - 1) + (card.count === 2 ? " repetida" : " repetidas")));
      row.append(info, action("Vender · " + card.price + " 🪙", () => sellCopy(card.sell), "Vender una copia de " + title + " por " + card.price + " monedas"));
      box.append(row);
    });
    return box;
  }
  root.DobbyAlbum = {packStatus, albumPage, shop, opening};
})(globalThis);
