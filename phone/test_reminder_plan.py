import datetime as dt
import unittest
from unittest.mock import patch
from test_skills80 import choice
from skills80 import parse
import travel_time


NOW=dt.datetime(2026,12,26,10,0).timestamp()


def plan(obj, text="图书馆研讨会程平办公室展厅"):
    return parse(choice(obj), text, False, NOW)


class Plans(unittest.TestCase):
    def test_guard(self):
        for task in [
            dict(action="task_state",op="done"),
            dict(action="event_alarm",title="研讨会",lead=600),
            dict(action="arrival",place="图书馆",title="还书"),
            dict(action="no_reply",sender="程平",title="核对",seconds=7200),
            dict(action="save_place",place="办公室"),
            dict(action="departure",title="展厅",event="2026-12-28T11:00+08:00",travel=600)
        ]:
            plan(task)
            with self.assertRaises(ValueError):
                parse(choice(task),"图书馆研讨会程平办公室展厅", True, NOW)
            with self.assertRaises(ValueError):
                plan(dict(task, injected="x"))

    def test_bad_scope_time(self):
        for task in [
            dict(action="task_state",op="delete"),
            dict(action="arrival",place="家",title="拿书"),
            dict(action="no_reply",sender="程平",title="核对",seconds=-2),
            dict(action="no_reply",sender="程平",title="核对",app="other",seconds=300),
            dict(action="departure",title="展厅",event="2026-12-28T11:00+08:00",travel=True),
            dict(action="event_alarm",title="展厅",event="2026-12-28T11:00",lead=60),
            dict(action="remind",title="A",seconds=30,repeat="daily",exclude=["2027-02-29"]),
            dict(action="remind",title="A",seconds=30,repeat="daily",zone="Unknown/Place")
        ]:
            with self.assertRaises(ValueError):
                plan(task)

    def test_traffic(self):
        task=plan(dict(action="departure",title="研讨会",event="2026-12-28T11:00+08:00",travel=2400,prep=600))
        self.assertEqual(task["lead"],3000)
        self.assertNotIn("route",task)
        self.assertEqual(travel_time.duration(dict(status="1",route=dict(paths=[dict(cost=dict(duration="3200"))]))),3200)
        with self.assertRaises(ValueError):
            travel_time.duration(dict(status="0"))
        with self.assertRaises(ValueError):
            travel_time.point("1,2")

    def test_repeat(self):
        t=plan(dict(action="remind",title="a",seconds=70,repeat="cn_workday",exclude=["2027-01-07"]))
        self.assertEqual(t["repeat"],"cn_workday|Asia/Shanghai|2027-01-07")


class NoLocationDisclosure(unittest.IsolatedAsyncioTestCase):
    async def test_configured_route_and_provider_outage(self):
        from unittest.mock import AsyncMock, MagicMock
        profile = dict(start="116.30,39.91",end="116.20,39.80",key="fixture")
        session = MagicMock()
        response = MagicMock()
        response.json = AsyncMock(return_value=dict(status="1",route=dict(paths=[dict(cost=dict(duration="3720"))])))
        session.get.return_value.__aenter__.return_value = response
        travel_time._cache.clear()
        with patch("travel_time.config",return_value=profile), patch("travel_time.aiohttp.ClientSession") as client:
            client.return_value.__aenter__.return_value = session
            self.assertEqual(await travel_time.estimate(None,"lab","one"),3720)
            self.assertEqual(await travel_time.estimate(None,"lab","one"),3720)
            session.get.assert_called_once()
            session.get.side_effect=TimeoutError
            self.assertEqual(await travel_time.estimate(None,"lab","two"),0)
        travel_time._cache.clear()

    async def test_no_route_no_request(self):
        with patch("travel_time.config",return_value=None), patch("travel_time.aiohttp.ClientSession") as client:
            self.assertEqual(await travel_time.estimate(None,"synthetic","abc"),0)
            client.assert_not_called()
