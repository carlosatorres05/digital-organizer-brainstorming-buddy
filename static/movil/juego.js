// Racha y monedas en el celular (0.1.63): la misma cuenta que workbench/job_game.py, en JavaScript.
// La PC y el celular guardan solo hechos (monedas por una vacante, compras, canjes y deshacer) y calculan con esto
// lo demás: bonos, protectores usados, racha y saldo. Si cambias una regla aquí, cámbiala también en job_game.py:
// tests/test_movil.py corre las dos cuentas con los mismos datos y avisa si no dan lo mismo.
// 0.1.71: las semanas con temas pendientes de LinkedIn (marca «linkedin_due», la pone la PC) piden también 1 post.
// 0.1.72: tareas propias que dan monedas (hecho «task», ref «<tarea>|<periodo>») y racha de días seguidos con algo hecho.
// 0.1.80: secciones, veces por día o semana (las de más con «extra»), días fijos («dias», lunes = 0) y refs «…|<n>» desde la 2.ª vez.
(function (root) {
  "use strict";
  var DEFAULTS = {cv_sent: 100, prepared: 20, follow_up: 30, weekly_goal: 50, streak_bonus: 200,
    coins_per_pound: 100, shield_price: 300, goal_start: 1, goal_step_weeks: 4, goal_max: 5, linkedin_post: 50, linkedin_weekly: 1};
  var LIMITS = {cv_sent: [0, 10000], prepared: [0, 10000], follow_up: [0, 10000], weekly_goal: [0, 10000], streak_bonus: [0, 100000],
    coins_per_pound: [1, 100000], shield_price: [0, 100000], goal_start: [1, 20], goal_step_weeks: [1, 52], goal_max: [1, 50],
    linkedin_post: [0, 10000], linkedin_weekly: [0, 1]};
  var LABELS = {card_sale: "Venta de carta repetida", cv_sent: "CV enviado", prepared: "Candidatura preparada", follow_up: "Seguimiento", weekly_goal: "Meta de la semana",
    streak_bonus: "Racha", reward: "Premio", cash: "Dinero para gastar", shield: "Protector de racha", shield_used: "Protector usado",
    linkedin_post: "Post de LinkedIn", linkedin_due: "Semana con temas pendientes", task: "Tarea"};
  var STATE_REASON = {enviada: "cv_sent", preparada: "prepared", seguimiento: "follow_up"};
  var BACK = {cv_sent: ["nueva", "interesa", "preparada"], prepared: ["nueva", "interesa"], follow_up: ["nueva", "interesa", "preparada", "enviada"]};
  var BONUSES = ["weekly_goal", "streak_bonus"];
  var SHOWN_UNDO = ["cv_sent", "prepared", "follow_up", "linkedin_post", "task"];  // Undone earnings that the history shows.
  var ACTIVE = ["cv_sent", "prepared", "follow_up", "linkedin_post", "task"];  // What keeps the streak of days going.
  var EVERY = ["dia", "dias", "semana", "una"];  // Each day, on some days of the week (0.1.80), each week, or once.
  var MAX_TIMES = 20;  // Times a task counts in one day or week, extra ones included.
  var DAY_NAMES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos"];
  var MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  var HISTORY = 40;

  // Fechas: días como «2026-11-23» y momentos UTC como «2026-11-23T10:00:00+00:00», igual que la PC.
  // Node can run the stand-alone calculation for historical London fixtures.
  var legacyDay = new Intl.DateTimeFormat("en-CA", {timeZone:"Europe/London", year:"numeric", month:"2-digit", day:"2-digit"});
  function legacyDate(moment) {
    var p = Object.fromEntries(legacyDay.formatToParts(new Date(moment)).map(part => [part.type, part.value]));
    return p.year + "-" + p.month + "-" + p.day;
  }
  function londonDay(moment) {
    return root.DobbyRegion ? root.DobbyRegion.day(moment) : legacyDate(moment);
  }
  function earnedDay(event) {
    return detailOf(event).local_day || legacyDate(event.created_at);
  }
  function utcDay(day) { var bits = String(day).slice(0, 10).split("-").map(Number); return new Date(Date.UTC(bits[0], bits[1] - 1, bits[2])); }
  function addDays(day, count) { var date = utcDay(day); date.setUTCDate(date.getUTCDate() + count); return date.toISOString().slice(0, 10); }
  function weekday(day) { return (utcDay(day).getUTCDay() + 6) % 7; }  // Monday 0 … Sunday 6, like Python.
  function monday(day) { return addDays(day, -weekday(day)); }
  function stamp(moment) { return new Date(moment).toISOString().slice(0, 19) + "+00:00"; }
  function weekOf(moment) { return monday(londonDay(moment)); }
  function londonStart(day) {
    // First instant of the civil day, including half-hour offsets and gaps at midnight.
    var noon = utcDay(day).getTime(), low = noon - 36 * 3600000, high = noon + 36 * 3600000;
    while (high - low > 1000) {
      var mid = Math.floor((low + high) / 2000) * 1000;
      if (londonDay(mid) < day) low = mid; else high = mid;
    }
    return stamp(high);
  }
  function dayText(day) { var bits = String(day).slice(0, 10).split("-").map(Number); return bits[2] + " " + MONTHS[bits[1] - 1]; }
  function before(a, b) { return a < b ? -1 : a > b ? 1 : 0; }  // Same order as Python strings.

  function rulesFor(versions, week) {
    var values = Object.assign({}, DEFAULTS);
    (versions || []).slice().sort(function (a, b) { return before(a.from_week, b.from_week); }).forEach(function (version) {
      if (version.from_week <= week) Object.assign(values, version.values);
    });
    return values;
  }
  function isDerived(event) {
    return event.kind === "shield_used" || (BONUSES.indexOf(event.reason) >= 0 && (event.kind === "earn" || event.kind === "undo"));
  }
  function detailOf(event) {
    if (event.detail && typeof event.detail === "object") return event.detail;
    try { return JSON.parse(event.detail || "{}"); } catch (error) { return {}; }
  }

  // Mismo sorteo de la primera colección que workbench/game_album.py.
  function packCards(day) {
    var state = Math.imul(Number(day.replace(/-/g, "")), 2654435761) >>> 0, cards = [];
    for (var slot = 0; slot < 3; slot++) {
      state = (Math.imul(1664525, state) + 1013904223) >>> 0;
      var roll = state % 100, variant = Math.floor(state / 100);
      if (roll < 58) cards.push(variant % 6);
      else if (roll < 86) cards.push(6 + variant % 3);
      else if (roll < 97) cards.push(9 + variant % 2);
      else cards.push(11);
    }
    return cards;
  }
  // Print indexes and draws mirror workbench/game_album.py.
  const albumTiers = [[0, 1, 2, 3, 4, 5, 12], [6, 7, 8, 13, 15, 16], [9, 10, 14, 17, 18], [11, 19]];
  const printPrices = [5, 15, 35, 80, 240];
  const baseTiers = [];
  albumTiers.forEach((group, tier) => group.forEach(card => { baseTiers[card] = tier; }));

  function setCards(day) {
    let state = Math.imul(Number(day.replace(/-/g, "")), 2654435761) >>> 0;
    function draw(limit) {
      state ^= state << 13;
      state ^= state >>> 17;
      state ^= state << 5;
      return (state >>> 0) % limit;
    }
    return Array.from({length:3}, () => {
      const roll = draw(100);
      const pool = albumTiers[roll < 58 ? 0 : roll < 86 ? 1 : roll < 97 ? 2 : 3];
      const card = pool[draw(pool.length)];
      return card + (draw(100) < 5 ? baseTiers.length : 0);
    });
  }

  function dailyTasks(counted, goals) {
    var groups = new Map(), daily = new Map();
    Object.values(counted).forEach(function (event) {
      if (event.reason !== "task") return;
      var ref = String(event.ref).split("|");
      if (ref.length !== 2 && ref.length !== 3) return;
      var period = ref[0] + "|" + ref[1];
      if (!groups.has(period)) groups.set(period, []);
      groups.get(period).push(event);
    });
    groups.forEach(function (marks) {
      var task = marks[0].ref.split("|")[0];
      var completed = marks.find(function (event, index) {
        var goal = event.detail && event.detail.goal;
        return index + 1 >= (Number.isInteger(goal) && goal > 0 ? goal : goals[task] || 1);
      });
      if (!completed) return;
      var day = earnedDay(completed);
      if (!daily.has(day)) daily.set(day, new Set());
      daily.get(day).add(task);
    });
    return daily;
  }
  function collection(facts, daily, today) {
    var opened = {}, editions = {}, sales = new Map(), copies = Array.from({length:baseTiers.length * 2}, function () { return []; });
    facts.forEach(function (event) {
      if (event.kind !== "mark") return;
      var ref = event.ref;
      if (event.reason === "pack_open" && /^\d{4}-\d{2}-\d{2}$/.test(ref)) {
        var day = new Date(ref + "T00:00:00Z");
        if (Number.isFinite(day.getTime()) && day.toISOString().slice(0, 10) === ref) {
          const edition = event.detail && event.detail.edition === 2 ? 2 : 1;
          editions[ref] = Math.min(editions[ref] || edition, edition);
        }
      } else if (event.reason === "card_sale" && !sales.has(ref)) sales.set(ref, event);
    });
    Object.keys(editions).sort().forEach(function (day) {
      const old = editions[day] === 1;
      opened[day] = old ? packCards(day) : setCards(day);
      opened[day].forEach(function (card, slot) { copies[card].push((old ? "" : "v2/") + day + "/" + slot); });
    });
    var credits = [];
    var cards = copies.map(function (owned, card) {
      var price = printPrices[baseTiers[card % baseTiers.length] + Math.floor(card / baseTiers.length)];
      var kept = owned.filter(function (ref) { return !sales.has(ref); });
      if (owned.length && !kept.length) kept.push(owned[0]);
      owned.forEach(function (ref) {
        if (sales.has(ref) && ref !== kept[0]) credits.push(Object.assign({}, sales.get(ref), {kind:"earn", coins:price, detail:{}}));
      });
      return {count:kept.length, price:price, sell:kept.length > 1 ? kept[kept.length - 1] : null};
    });
    var ready = Array.from(daily.keys()).filter(function (day) { return daily.get(day).size >= 3 && !opened[day] && day <= today; }).sort();
    return {album:{today:today, progress:Math.min(3, daily.has(today) ? daily.get(today).size : 0), ready:ready, opened:opened, cards:cards}, credits:credits};
  }
  function albumAction(album, action, ref, context) {
    if (action === "open") {
      if (album.opened[ref]) return {};
      if (album.ready.indexOf(ref) < 0) return {error:"Ese sobre todavía no está disponible."};
      return {fact:fact(context, "mark", "pack_open", 0, ref, {edition:2})};
    }
    if (action !== "sell" || !ref || !album.cards.some(function (card) { return card.sell === ref; }))
      return {error:"Esa copia ya se vendió o es la última de tu álbum."};
    return {fact:fact(context, "mark", "card_sale", 0, ref)};
  }

  function compute(events, versions, started, today, goals) {
    var facts = events.filter(function (event) { return !isDerived(event); })
      .map(function (event) { return Object.assign({}, event, {detail: detailOf(event)}); })
      .sort(function (a, b) { return before(a.created_at, b.created_at) || before(a.id, b.id); });
    var undone = {}, counted = {}, countedIds = {}, sent = {}, posts = {}, due = {};
    facts.forEach(function (event) { if (event.kind === "undo") undone[event.ref] = true; });
    facts.forEach(function (event) {  // The same vacancy marked on two devices counts once: the first.
      var key = JSON.stringify([event.reason, event.ref === undefined ? null : event.ref]);
      if (event.kind === "earn" && !undone[event.id] && !counted[key]) { counted[key] = event; countedIds[event.id] = true; }
    });
    Object.keys(counted).forEach(function (key) {
      var event = counted[key], into = event.reason === "cv_sent" ? sent : event.reason === "linkedin_post" ? posts : null;
      if (into) (into[event.week] = into[event.week] || []).push(event.created_at);
    });
    Object.keys(sent).forEach(function (week) { sent[week].sort(before); });
    Object.keys(posts).forEach(function (week) { posts[week].sort(before); });
    // Weeks that had LinkedIn topics pending: they ask for a post too (unless that mark was undone).
    facts.forEach(function (event) { if (event.kind === "mark" && event.reason === "linkedin_due" && !undone[event.id]) due[event.week] = true; });
    var spends = facts.filter(function (event) { return event.kind === "spend" && !undone[event.id]; });
    var shields = spends.filter(function (event) { return event.reason === "shield"; });
    var current = monday(today), week = [started, current].concat(facts.filter(function (event) { return event.week; })
      .map(function (event) { return event.week; })).sort(before)[0];
    var weeks = [], derived = [], used = {}, streak = 0, best = 0;
    while (week <= current) {
      var rules = rulesFor(versions, week);
      var goal = Math.min(rules.goal_max, rules.goal_start + Math.floor(streak / rules.goal_step_weeks));
      var times = sent[week] || [], posted = posts[week] || [], needsPost = Boolean(rules.linkedin_weekly) && Boolean(due[week]);
      var item = {start: week, count: times.length, goal: goal, needs_post: needsPost, posts: posted.length};
      if (times.length >= goal && (posted.length || !needsPost)) {
        streak += 1; item.status = "cumplida";
        // The bonus arrives with the CV that met the goal, or with the post if that came later.
        var moment = needsPost && before(posted[0], times[goal - 1]) > 0 ? posted[0] : times[goal - 1];
        if (rules.weekly_goal) derived.push({id: "weekly_goal:" + week, created_at: moment, kind: "earn", reason: "weekly_goal",
          coins: rules.weekly_goal, ref: week, week: week, detail: {label: "semana del " + dayText(week) + " · meta de " + goal}});
        if (streak % rules.goal_step_weeks === 0 && rules.streak_bonus) derived.push({id: "streak_bonus:" + week, created_at: moment,
          kind: "earn", reason: "streak_bonus", coins: rules.streak_bonus, ref: week, week: week, detail: {label: streak + " semanas seguidas"}});
      } else if (week === current) {
        item.status = "en_curso";
      } else {
        var spare = null;  // A protector bought that week or before, not used yet, saves it.
        for (var index = 0; index < shields.length && !spare; index++) if (!used[shields[index].id] && shields[index].week <= week) spare = shields[index];
        if (spare) {
          used[spare.id] = week; item.status = "protegida";
          derived.push({id: "shield_used:" + week, created_at: londonStart(addDays(week, 7)), kind: "shield_used", reason: "shield_used",
            coins: 0, ref: week, week: week, detail: {shield: spare.id}});
        } else { item.status = "fallida"; streak = 0; }
      }
      item.streak = streak; best = Math.max(best, streak); weeks.push(item);
      week = addDays(week, 7);
    }
    var album = collection(facts, dailyTasks(counted, goals || {}), today);
    derived = derived.concat(album.credits);
    var balance = 0;
    Object.keys(counted).forEach(function (key) { balance += counted[key].coins; });
    spends.forEach(function (event) { balance += event.coins; });
    derived.forEach(function (item) { balance += item.coins; });
    var dayset = {}, done = {}, marks = {};
    Object.keys(counted).forEach(function (key) {
      var event = counted[key];
      if (ACTIVE.indexOf(event.reason) >= 0) dayset[earnedDay(event)] = true;
      if (event.reason === "task") {
        done[event.ref] = event.id;
        // {task: {period: [fact ids]}} from «<task>|<period>» (the first time) and «…|<n>», like task_marks.
        var parts = String(event.ref === null || event.ref === undefined ? "" : event.ref).split("|");
        if (parts.length === 2 || parts.length === 3) {
          var periods = marks[parts[0]] = marks[parts[0]] || {};
          (periods[parts[1]] = periods[parts[1]] || []).push(event.id);
        }
      }
    });
    return {album: album.album, facts: facts, undone: undone, counted: countedIds, weeks: weeks, best: best, derived: derived, used: used, balance: balance,
      days: Object.keys(dayset).sort(before), done: done, marks: marks};
  }

  // Tareas y racha de días (0.1.72), igual que day_streak, task_view y sort_tasks de job_game.py.
  function periodOf(every, today) { return every === "dia" || every === "dias" ? today : every === "semana" ? monday(today) : "una"; }
  function parseDays(value) {  // Monday 0 … Sunday 6, from «0,2,4» or a list: sorted, once each.
    var items = Array.isArray(value) ? value : String(value === null || value === undefined ? "" : value).split(","), found = {};
    items.forEach(function (item) { var text = String(item).trim(); if (/^[0-9]+$/.test(text) && Number(text) <= 6) found[Number(text)] = true; });
    return Object.keys(found).map(Number).sort(function (a, b) { return a - b; });
  }
  function daysText(days) {
    days = parseDays(days);
    if (days.length === 7) return "todos los días";
    if (days.join(",") === "0,1,2,3,4") return "de lunes a viernes";
    if (days.join(",") === "5,6") return "los fines de semana";
    var names = days.map(function (day) { return DAY_NAMES[day]; });
    return "los " + (names.length > 1 ? names.slice(0, -1).join(", ") + " y " + names[names.length - 1] : names.join(""));
  }
  function whenText(every, times, days) {
    if (every === "una") return "una vez";
    if (every === "dias") return (times > 1 ? times + " veces " : "") + daysText(days);
    if (times > 1) return times + " veces " + (every === "dia" ? "al día" : "por semana");
    return every === "dia" ? "cada día" : "cada semana";
  }
  function nearDay(day, days, step) {  // The closest day before (-1) or after (1) that is one of the task's days.
    for (var offset = 1; offset <= 7; offset++) { var candidate = addDays(day, offset * step); if (days.indexOf(weekday(candidate)) >= 0) return candidate; }
    return null;
  }
  function nextRef(taskId, period, done) {
    var number = 1, ref = function (n) { return n === 1 ? taskId + "|" + period : taskId + "|" + period + "|" + n; };
    while (done[ref(number)]) number += 1;
    return {ref: ref(number), number: number};
  }
  function dayStreak(days, today) {
    var active = {};
    days.forEach(function (day) { active[day] = true; });
    var cursor = active[today] ? today : addDays(today, -1), current = 0;
    while (active[cursor]) { current += 1; cursor = addDays(cursor, -1); }
    var best = 0, run = 0, last = null;
    days.forEach(function (day) {
      run = last !== null && addDays(last, 1) === day ? run + 1 : 1;
      best = Math.max(best, run); last = day;
    });
    var start = monday(today), week = [];  // 0.1.73: this week, Monday to Sunday, for the calendar of flames.
    for (var offset = 0; offset < 7; offset++) week.push(Boolean(active[addDays(start, offset)]));
    return {current: current, best: best, today: Boolean(active[today]), week: week};
  }
  function taskView(task, marks, today, sections) {
    var every = task.every, days = parseDays(task.days);
    var goal = every === "una" ? 1 : Math.max(1, Math.min(MAX_TIMES, Number(task.times) || 1)), extra = Boolean(task.extra) && every !== "una";
    var mine = marks[task.id] || {}, period = periodOf(every, today), facts = mine[period] || [];
    var scheduled = every !== "dias" || days.indexOf(weekday(today)) >= 0, streak = 0;
    var met = function (day) { return (mine[day] || []).length >= goal; }, cursor;
    if (every === "dia" || every === "semana") {
      var step = every === "dia" ? 1 : 7;
      cursor = facts.length >= goal ? period : addDays(period, -step);
      while (met(cursor)) { streak += 1; cursor = addDays(cursor, -step); }
    } else if (every === "dias" && days.length) {
      cursor = scheduled && facts.length >= goal ? today : nearDay(today, days, -1);
      while (met(cursor)) { streak += 1; cursor = nearDay(cursor, days, -1); }
    }
    var section = String(task.section || "");
    if (sections && !sections[section]) section = "";  // Its section was taken off: it shows in «Sin sección».
    var upcoming = every === "dias" && days.length && !scheduled ? nearDay(today, days, 1) : null;
    return {id: task.id, name: task.name, coins: task.coins, every: every, section: section, times: goal, extra: extra, days: days,
      when: whenText(every, goal, days), count: facts.length, done: facts.length >= goal, fact: facts.length ? facts[facts.length - 1] : null,
      can: scheduled && facts.length < (every === "una" ? 1 : extra ? MAX_TIMES : goal),
      today: every === "dia" || (every === "dias" && scheduled), next: upcoming, streak: streak};
  }
  function refusal(view) {  // Why a task cannot count once more right now, in words.
    var when = view.every === "semana" ? "esta semana" : "hoy";
    if (view.every === "una") return "Ya la marcaste como hecha.";
    if (view.every === "dias" && !view.today) return "«" + view.name + "» toca " + daysText(view.days) + "; hoy no cuenta.";
    if (view.extra) return "Ya la marcaste " + MAX_TIMES + " veces " + when + ": es el máximo.";
    return view.times === 1 ? "Ya la marcaste " + when + "." : "Ya la hiciste las " + view.times + " veces de " + when + ".";
  }
  function sortTasks(tasks) {
    var rank = function (task) { var index = EVERY.indexOf(task.every); return index < 0 ? 9 : index; };
    return (tasks || []).slice().sort(function (a, b) { return rank(a) - rank(b) || before(a.name, b.name) || before(a.id, b.id); });
  }
  function sortSections(sections) {
    return (sections || []).slice().sort(function (a, b) {
      return (Number(a.position) || 0) - (Number(b.position) || 0) || before(a.name, b.name) || before(a.id, b.id);
    });
  }
  function sectionViews(sections, views) {  // Each section with how many of its tasks are today's and how many of those are done.
    return sortSections(sections).map(function (section) {
      var mine = views.filter(function (view) { return view.section === section.id; }), today = mine.filter(function (view) { return view.today; });
      return {id: section.id, name: section.name, icon: section.icon || "", tasks: mine.length, today: today.length,
        done: today.filter(function (view) { return view.done; }).length};
    });
  }

  function publicEvent(event) {
    var detail = detailOf(event), label = LABELS[event.reason] || event.reason;
    if (["cv_sent", "prepared", "follow_up", "linkedin_post"].indexOf(event.reason) >= 0 && detail.title) {
      label += " · " + String(detail.title) + (detail.employer ? " · " + String(detail.employer) : "");
    } else if (BONUSES.indexOf(event.reason) >= 0 && detail.label) label = LABELS[event.reason] + " · " + detail.label;
    else if (event.reason === "reward" || event.reason === "task") {
      label += " · " + String(detail.name || "");
      if (event.reason === "task" && /^[0-9]+$/.test(String(detail.time === undefined || detail.time === null ? "" : detail.time)) && Number(detail.time) > 1)
        label += " · " + Number(detail.time) + ".ª vez";
    }
    else if (event.reason === "cash") label += " · £" + String(detail.pounds || "");
    else if (event.reason === "shield_used") label += " · semana del " + dayText(event.ref);
    if (event.kind === "undo") label = "Deshecho · " + label;
    return {id: event.id, at: event.created_at, kind: event.kind, reason: event.reason, coins: event.coins, label: label, undone: Boolean(event.undone)};
  }
  // Pence written as «12.30», rounding a half to the even penny like Python's Decimal.
  function money(numerator, denominator) {
    var sign = numerator < 0 ? "-" : "", top = Math.abs(numerator) * 100, bottom = Math.abs(denominator);
    var pence = Math.floor(top / bottom), rest = top - pence * bottom;
    if (rest * 2 > bottom || (rest * 2 === bottom && pence % 2 === 1)) pence += 1;
    return sign + Math.floor(pence / 100) + "." + String(pence % 100).padStart(2, "0");
  }
  function pence(text) { var bits = String(text || "0").split("."); return Number(bits[0]) * 100 + Number((bits[1] || "").padEnd(2, "0").slice(0, 2)); }

  function present(result, rules, rewards, today, tasks, sections) {
    var weeks = result.weeks, current = weeks[weeks.length - 1], previous = weeks.length > 1 ? weeks[weeks.length - 2] : null;
    var alive = current.status === "cumplida" || (previous !== null && (previous.status === "cumplida" || previous.status === "protegida"));
    var streak = current.status === "cumplida" ? current.streak : (previous ? previous.streak : 0);
    var step = rules.goal_step_weeks, entering = previous ? previous.streak : 0;
    var risesIn = current.goal >= rules.goal_max ? null : step - entering % step;
    var spends = result.facts.filter(function (event) { return event.kind === "spend" && !result.undone[event.id]; });
    var cash = 0;
    spends.forEach(function (event) { if (event.reason === "cash") cash += pence(event.detail.pounds); });
    var shown = [];
    result.facts.forEach(function (event) {
      var gone = Boolean(result.undone[event.id]);
      if (event.kind === "earn" && (result.counted[event.id] || gone)) shown.push([event.created_at, 0, Object.assign({}, event, {undone: gone})]);
      else if (event.kind === "spend") shown.push([event.created_at, 0, Object.assign({}, event, {undone: gone})]);
      else if (event.kind === "undo" && SHOWN_UNDO.indexOf(event.reason) >= 0) shown.push([event.created_at, 0, event]);
    });
    result.derived.forEach(function (item) { shown.push([item.created_at, 1, item]); });
    shown.sort(function (a, b) { return before(a[0], b[0]) || a[1] - b[1]; });
    var earned = 0, cvs = 0;
    result.facts.forEach(function (event) { if (result.counted[event.id]) { earned += event.coins; if (event.reason === "cv_sent") cvs += 1; } });
    result.derived.forEach(function (item) { earned += item.coins; });
    var start = monday(today), live = {};
    (sections || []).forEach(function (section) { live[section.id] = true; });
    var views = sortTasks(tasks).map(function (task) { return taskView(task, result.marks, today, live); });
    return {
      album: result.album, balance: result.balance, pounds: money(result.balance, rules.coins_per_pound), cash_total: money(cash, 100),
      earned: earned, cvs: cvs,
      streak: {current: alive ? streak : 0, best: result.best, alive: alive, at_risk: current.status === "en_curso" && weekday(today) >= 4},
      week: {start: current.start, status: current.status, count: current.count, goal: current.goal, needs_post: current.needs_post,
        posts: current.posts, end: addDays(start, 6),
        days_left: 6 - weekday(today), met: current.status === "cumplida", goal_rises_in: risesIn, next_goal: risesIn === null ? null : current.goal + 1},
      weeks: weeks.slice(-12).map(function (item) { return {start: item.start, status: item.status, count: item.count, goal: item.goal, streak: item.streak}; }),
      shields: spends.filter(function (event) { return event.reason === "shield" && !result.used[event.id]; }).length,
      rewards: rewards, rules: rules,
      history: shown.map(function (entry) { return publicEvent(entry[2]); }).reverse().slice(0, HISTORY),
      days: dayStreak(result.days, today),
      tasks: views,
      sections: sectionViews(sections, views)
    };
  }

  // Lo que hace the owner en el celular: devuelven hechos nuevos para guardar (o un error en palabras).
  function newId() {
    if (root.crypto && root.crypto.randomUUID) return root.crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (char) {
      var value = Math.random() * 16 | 0; return (char === "x" ? value : (value & 3 | 8)).toString(16);
    });
  }
  function fact(context, kind, reason, coins, ref, detail) {
    var at = stamp(context.now);
    return {id: newId(), created_at: at, device: context.device, kind: kind, reason: reason, coins: coins,
      ref: ref === undefined ? null : ref, week: weekOf(at), detail: Object.assign({}, detail, {local_day:londonDay(at)})};
  }
  function undoFact(context, event, why) {
    return fact(context, "undo", event.reason, -event.coins, event.id, Object.assign({why: why}, detailOf(event)));
  }
  function onState(result, rules, vacancy, state, context) {
    var active = {}, added = [];
    result.facts.forEach(function (event) {
      if (event.kind === "earn" && event.ref === vacancy.id && !result.undone[event.id]) (active[event.reason] = active[event.reason] || []).push(event);
    });
    Object.keys(BACK).forEach(function (reason) {
      if (BACK[reason].indexOf(state) >= 0 && active[reason]) {
        active[reason].forEach(function (event) { added.push(undoFact(context, event, "Volvió a otro estado")); });
        delete active[reason];
      }
    });
    var reason = STATE_REASON[state];
    if (reason && !active[reason] && (reason !== "follow_up" || active.cv_sent) && rules[reason])
      added.push(fact(context, "earn", reason, rules[reason], vacancy.id, {title: vacancy.title, employer: vacancy.employer}));
    return added;
  }
  function poundsToPence(text) {
    var value = String(text === undefined || text === null ? "" : text).replace(",", ".").trim().replace(/^£/, "");
    if (!/^\d+(\.\d+)?$/.test(value) && !/^\.\d+$/.test(value)) return null;
    var bits = value.split("."), whole = bits[0] || "0", decimals = (bits[1] || "");
    var amount = Number(whole) * 100 + Number(decimals.padEnd(2, "0").slice(0, 2));
    var tail = decimals.slice(2);  // Rounded to the penny like Decimal.quantize: a half goes to the even penny.
    if (tail && (tail[0] > "5" || (tail[0] === "5" && (/[1-9]/.test(tail.slice(1)) || amount % 2 === 1)))) amount += 1;
    return amount;
  }
  function redeem(result, rules, rewards, choice, context) {
    var reason, price, detail, ref = null;
    if (choice.shield) { reason = "shield"; price = rules.shield_price; detail = {name: "Protector de racha"}; }
    else if (choice.reward_id) {
      var reward = rewards.filter(function (item) { return item.id === choice.reward_id; })[0];
      if (!reward) return {error: "Ese premio ya no está en la tienda."};
      reason = "reward"; price = reward.price; detail = {name: reward.name}; ref = reward.id;
    } else {
      var amount = poundsToPence(choice.pounds);
      if (amount === null) return {error: "Escribe cuántas libras quieres canjear, por ejemplo 5 o 2.50."};
      if (amount < 1 || amount > 1000000) return {error: "Se canjea de £0.01 a £10,000."};
      price = Math.ceil(amount * rules.coins_per_pound / 100);
      reason = "cash"; detail = {pounds: Math.floor(amount / 100) + "." + String(amount % 100).padStart(2, "0")};
    }
    if (price > result.balance) return {error: "Te faltan " + (price - result.balance) + " monedas: tienes " + result.balance + " y cuesta " + price + "."};
    return {fact: fact(context, "spend", reason, -price, ref, detail)};
  }
  function doTask(result, tasks, identifier, context, today) {
    var task = (tasks || []).filter(function (item) { return item.id === identifier; })[0];
    if (!task) return {error: "Esa tarea ya no está en tu lista."};
    var view = taskView(task, result.marks, today);
    if (!view.can) return {error: refusal(view)};
    var period = periodOf(task.every, today), next = nextRef(task.id, period, result.done);
    var detail = {name: task.name, task: task.id, period: period, goal: view.times};
    if (next.number > 1) detail.time = next.number;
    return {fact: fact(context, "earn", "task", task.coins, next.ref, detail)};
  }
  function undo(result, identifier, context) {
    var event = result.facts.filter(function (item) { return item.id === identifier; })[0];
    if (!event || !(event.kind === "spend" || (event.kind === "earn" && event.reason === "task"))) return {error: "Solo se deshacen canjes, compras y tareas."};
    if (result.undone[event.id]) return {error: "Ese canje ya estaba deshecho."};
    if (result.used[event.id]) return {error: "Ese protector ya cuidó una semana de tu racha."};
    return {fact: undoFact(context, event, "Deshecho por {{owner}}")};
  }
  function checkRules(values, current) {
    var merged = Object.assign({}, current);
    for (var key in values) {
      if (!LIMITS[key]) continue;
      var number = Number(values[key]);
      if (!Number.isInteger(number)) return {error: "Los valores de las reglas son números enteros."};
      if (number < LIMITS[key][0] || number > LIMITS[key][1]) return {error: "«" + key + "» va de " + LIMITS[key][0] + " a " + LIMITS[key][1] + "."};
      merged[key] = number;
    }
    if (merged.goal_max < merged.goal_start) return {error: "La meta máxima no puede ser menor que la inicial."};
    return {values: merged};
  }

  var api = {DEFAULTS: DEFAULTS, LIMITS: LIMITS, STATE_REASON: STATE_REASON, londonDay: londonDay, monday: monday, weekOf: weekOf,
    londonStart: londonStart, stamp: stamp, rulesFor: rulesFor, compute: compute, present: present, publicEvent: publicEvent,
    onState: onState, redeem: redeem, undo: undo, checkRules: checkRules, newId: newId, dayText: dayText, poundsToPence: poundsToPence,
    albumAction: albumAction, doTask: doTask, sortTasks: sortTasks, EVERY: EVERY, MAX_TIMES: MAX_TIMES, parseDays: parseDays, daysText: daysText, whenText: whenText,
    sortSections: sortSections, weekday: weekday, addDays: addDays};
  root.DobbyJuego = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
