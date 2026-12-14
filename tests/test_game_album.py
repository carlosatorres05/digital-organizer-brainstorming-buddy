"""Sobres de DOBBY con dos copias ficticias, sin usar archivos personales."""
import json
from datetime import timedelta
from pathlib import Path
import subprocess

from test_job_game import GameTestCase, MONDAY
from workbench.job_game import GameError


class AlbumTests(GameTestCase):
    def task(self, name, times=1):
        state = self.game.save_task({"name":name, "coins":2, "every":"dia", "times":times, "extra":True})
        return next(task["id"] for task in state["tasks"] if task["name"] == name)

    def test_three_distinct_completed_tasks_and_undo(self):
        a, b, c = self.task("Andar"), self.task("Leer", 2), self.task("Escribir")
        for task in [a, a, b, c]:
            self.game.do_task(task)
        day = self.moment.date().isoformat()
        self.assertEqual(self.game.state()["album"]["progress"], 2)
        with self.assertRaises(GameError):
            self.game.album_action("open", day)
        self.game.do_task(b)
        state = self.game.state()
        self.assertEqual(state["album"]["ready"], [day])
        fact = next(t["fact"] for t in state["tasks"] if t["id"] == b)
        self.game.undo(fact)
        self.assertEqual(self.game.state()["album"]["ready"], [])
        self.game.do_task(b)
        first = self.game.album_action("open", day)["album"]
        self.assertEqual(len(first["opened"][day]), 3)
        for slot, index in enumerate(first["opened"][day]):
            if first["cards"][index]["count"] == 1:
                with self.assertRaises(GameError):
                    self.game.album_action("sell", f"v2/{day}/{slot}")
        self.assertEqual(self.game.album_action("open", day)["album"], first)
        self.game.undo(next(t["fact"] for t in self.game.state()["tasks"] if t["id"] == b))
        self.assertEqual(self.game.state()["album"]["opened"], first["opened"])
        self.moment += timedelta(days=1)
        self.assertEqual(self.game.state()["album"]["progress"], 0)

    def test_weekly_task_counts_on_london_day_of_completion_with_legacy_marks(self):
        from datetime import datetime, timezone
        from workbench.job_game import compute
        marks = []
        for index, at in enumerate(("2026-07-08T22:59:00+00:00", "2026-07-08T23:01:00+00:00")):
            marks.append({"id":str(index), "created_at":at, "device":"pc", "kind":"earn", "reason":"task",
                          "coins":1, "ref":"lectura|2026-07-06" + ("|2" if index else ""),
                          "detail":{}, "week":"2026-07-06"})
        first = datetime(2026,7,8,tzinfo=timezone.utc).date()
        for day, progress in ((first, 0), (first + timedelta(days=1), 1)):
            result = compute(marks, [], first - timedelta(days=2), day, {"lectura":2})
            self.assertEqual(result["album"]["progress"], progress)

    def test_phone_earns_opens_and_sells_then_two_copies_converge(self):
        a, b, c = (self.task(name) for name in ("Andar", "Leer", "Escribir"))
        for offset in range(5):
            self.moment = MONDAY + timedelta(days=offset)
            for task in (a, b, c):
                if task != c or offset != 4:
                    self.game.do_task(task)
            if offset < 4:
                self.game.album_action("open", self.moment.date().isoformat())
        copy = self.game.export()
        script = """
const fs = require('fs'), J = require('./static/movil/juego.js'), M = require('./static/movil/movil.js');
const [game, day, task] = JSON.parse(fs.readFileSync(0,'utf8')), pc = {game}, mine = M.emptyMine('telefono');
const ctx = {now:new Date(day+'T11:00:00Z'),device:'telefono'};
const play = () => M.play(pc, mine, day);
mine.events.push(J.doTask(play().result, play().tasks, task, ctx, day).fact);
mine.events.push(J.albumAction(play().view.album, 'open', day, ctx).fact);
const duplicate = play().view.album.cards.find(c => c.sell);
mine.events.push(J.albumAction(play().view.album, 'sell', duplicate.sell, ctx).fact);
console.log(JSON.stringify({events:mine.events, view:play().view, ref:duplicate.sell, price:duplicate.price}));
"""
        day = self.moment.date().isoformat()
        command = subprocess.run(["node", "-e", script], cwd=Path(__file__).resolve().parents[1],
                                 input=json.dumps([copy, day, c]).encode(), capture_output=True, check=True)
        phone = json.loads(command.stdout)
        # La PC también marca esa tercera tarea, abre el mismo sobre y vende la misma copia antes de sincronizar.
        self.game.do_task(c)
        self.game.album_action("open", day)
        balance = self.game.balance()
        self.game.album_action("sell", phone["ref"])
        payload = {"format":copy["format"], "events":phone["events"]}
        self.game.merge(payload)
        self.game.merge(payload)
        state = self.game.state()
        self.assertEqual(state["album"], phone["view"]["album"])
        self.assertEqual(state["balance"], phone["view"]["balance"])
        self.assertEqual(state["balance"], balance + phone["price"])
        self.assertEqual(len(state["album"]["opened"]), 5)
        self.assertEqual(sum(c["count"] for c in state["album"]["cards"]), 14)
        with self.assertRaises(GameError):
            self.game.album_action("sell", phone["ref"])
        for card in state["album"]["cards"]:
            if card["count"] == 1:
                self.assertIsNone(card["sell"])


    def test_legacy_pack_and_sale_survive_new_editions_and_mixed_devices(self):
        from workbench.game_album import collection
        day = "2026-01-01"
        def mark(reason, ref, detail):
            return {"kind":"mark", "reason":reason, "ref":ref, "detail":detail}
        old = mark("pack_open", day, {})
        new = mark("pack_open", day, {"edition":2})
        sale = mark("card_sale", day + "/2", {})
        for marks in ([new, old, sale], [sale, old, new], [old, sale]):
            album, credits = collection(marks, {}, day)
            self.assertEqual([4, 5, 4], album["opened"][day])
            self.assertEqual(1, album["cards"][4]["count"])
            self.assertEqual([5], [entry["coins"] for entry in credits])
            self.assertFalse(any(card["count"] for card in album["cards"][20:]))

    def test_print_prices_kept_copies_and_parity_for_all_twenty_cards(self):
        from datetime import date
        from workbench.game_album import collection
        first = date(2026, 1, 1)
        events = []
        for offset in range(2000):
            day = (first + timedelta(days=offset)).isoformat()
            events.append({"id":day, "kind":"mark", "reason":"pack_open", "ref":day, "device":"test",
                           "created_at":day+"T12:00:00Z", "coins":0, "week":day, "detail":{"edition":2}})
        today = events[-1]["ref"]
        before, _ = collection(events, {}, today)
        self.assertTrue(all(card["count"] >= 2 for card in before["cards"]))
        self.assertEqual([5,15,35,80], [before["cards"][i]["price"] for i in [0,6,9,11]])
        self.assertEqual([15,35,80,240], [before["cards"][i]["price"] for i in [20,26,29,31]])
        for index in (0, 20, 31):
            refs = [f"v2/{day}/{slot}" for day, pack in before["opened"].items()
                    for slot, card in enumerate(pack) if card == index]
            self.assertEqual(refs[-1], before["cards"][index]["sell"])
            for ref in reversed(refs[1:]):
                events.append({"id":ref, "kind":"mark", "reason":"card_sale", "ref":ref, "device":"test",
                               "created_at":today+"T13:00:00Z", "coins":0, "week":today, "detail":{}})
        album, credits = collection(events, {}, today)
        script = """
const fs = require('fs'), j = require('./static/movil/juego.js');
const [facts,day] = JSON.parse(fs.readFileSync(0,'utf8'));
const result = j.compute(facts,[],day,day,{});
console.log(JSON.stringify([result.album,result.derived.filter(e=>e.reason==='card_sale').reduce((a,e)=>a+e.coins,0)]));
"""
        run = subprocess.run(["node","-e",script], cwd=Path(__file__).resolve().parents[1],
                             input=json.dumps([events,today]).encode(), capture_output=True, check=True)
        mobile_album, mobile_credit = json.loads(run.stdout)
        self.assertEqual(mobile_album, album)
        expected = sum((before["cards"][i]["count"]-1) * before["cards"][i]["price"] for i in (0,20,31))
        self.assertEqual(expected, sum(item["coins"] for item in credits))
        self.assertEqual(mobile_credit, expected)
        for i in (0,20,31):
            self.assertEqual(album["cards"][i]["count"], 1)
            self.assertIsNone(album["cards"][i]["sell"])
