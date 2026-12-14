// Corre la cuenta del juego del celular (static/movil/juego.js) con los casos que manda tests/test_movil.py.
// Entrada (stdin): {"cases": [{events, versions, started, today, rewards}], "moments": ["2026-03-29T00:30:00+00:00", ...]}
// Salida (stdout): {"states": [...], "moments": [{week, start}]}
const juego = require("../static/movil/juego.js");
let input = "";
process.stdin.on("data", chunk => { input += chunk; });
process.stdin.on("end", () => {
  const data = JSON.parse(input);
  const states = data.cases.map(item => {
    const result = juego.compute(item.events, item.versions, item.started, item.today);
    return juego.present(result, juego.rulesFor(item.versions, juego.monday(item.today)), item.rewards, item.today, item.tasks, item.sections);
  });
  const moments = (data.moments || []).map(moment => ({week: juego.weekOf(moment), start: juego.londonStart(juego.londonDay(moment))}));
  const pounds = (data.pounds || []).map(text => juego.poundsToPence(text));
  process.stdout.write(JSON.stringify({states, moments, pounds}));
});
