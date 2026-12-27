"""Only isolated synthetic features, temporary pairing and local journal."""
import datetime as dt
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from day_book import DayBook
import speaker_live as live
import speaker_memory as memory
from research import owner_id


class LearningTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        env = patch.dict(os.environ, SECRETARY_VOICE_PROFILES=temp.name)
        env.start()
        self.addCleanup(env.stop)
        # Same disposable day-book fixture as test_day_book. Speaker files
        # themselves exercise real Windows protection and verification.
        encryption = patch("day_book.encrypted")
        encryption.start()
        self.addCleanup(encryption.stop)
        key = root / "phone"
        key.write_bytes(b"fixture")
        self.lab = SimpleNamespace(phone=SimpleNamespace(file=key), day=DayBook(root,key))
        self.owner = owner_id(self.lab.phone)
        self.engine = SimpleNamespace(np=np, unit=lambda v:v/np.linalg.norm(v))
        self.me, self.a, self.b, self.c = np.eye(4,dtype="<f4")
        self.now = dt.datetime(2032,1,1,14,0,0)
        self.restart()

    def restart(self):
        self.session = memory.Learning(self.owner, self.engine)
        self.turns = live.VoiceTurns()
        self.now += dt.timedelta(days=1)

    def add(self, n, vector, score, raw="明天讨论新计划。", duration=3, db=-22):
        uid = f"{n:016x}"
        stamp = self.now+dt.timedelta(seconds=n*4)
        self.lab.day.record(raw,raw,False,stamp,uid=uid)
        sample = live.Sample(vector,score,duration,db)
        result = live.decide(score,duration,db < -28,vector)
        label, updates = self.turns.add(n,n*4,raw,result,sample)
        return self.session.review(self.turns,n,stamp,uid,raw,label,updates)

    def guest(self):
        self.add(1,self.a,.15,"周末去公园。")
        label, updates, view = self.add(2,.92*self.a+.392*self.c,.12,"出发前先去图书馆。")
        self.assertTrue(memory.PERSON.fullmatch(label))
        self.assertEqual(updates,[dict(clip_id=1,speaker=label)])
        self.assertEqual(set(view["stars"].values()),{label})
        self.assertEqual(len(view["stars"]),2)
        return label

    def test_owner_cross_session_revocation_and_no_chained_learning(self):
        label, _, view = self.add(1,self.me,.85)
        self.assertEqual(label,"self")
        self.assertEqual(view["stars"],{"0000000000000001":"self"})
        self.assertNotIn(self.me.tobytes(),memory._file(self.owner).read_bytes())
        self.restart()
        self.assertEqual(self.add(2,self.me,.52)[0],"self")
        self.assertEqual(len(memory.change(self.owner,dict(op="view"))["stars"]),1)
        view=memory.change(self.owner,dict(op="withdraw",scope=self.owner,id="self",uid="0000000000000001"))
        self.assertEqual(view["stars"],{})
        self.restart()
        self.assertNotEqual(self.add(3,self.me,.52)[0],"self")

    def test_weak_duplicate_or_context_only_never_starred(self):
        self.add(1,self.me,.89,duration=.65)
        self.add(2,self.me,.89,db=-46)
        self.add(3,self.me,.63)
        self.assertEqual(memory.change(self.owner,dict(op="view"))["stars"],{})
        self.add(4,self.me,.87)
        self.add(5,self.me,.88)
        self.assertEqual(len(memory.change(self.owner,dict(op="view"))["stars"]),1)

    def test_reconnect_rename_and_verified_recall(self):
        pid = self.guest()
        self.restart()
        self.add(3,self.me,.85,"我想去湖边。")
        self.assertEqual(self.add(4,self.a,.17,"可以带上风筝。")[0],pid)
        result = memory.recall(self.lab,"上次我和发言者A聊了什么？")
        self.assertIn("风筝",result["text"])
        self.assertIn("湖边",result["text"])
        view = memory.change(self.owner,dict(op="rename",scope=self.owner,id=pid,name="小林"))
        self.assertEqual(view["names"][pid],"小林")
        answer = memory.recall(self.lab,"小林说过什么？")
        self.assertIn("小林",answer["text"])
        self.assertIn("voice-20320103-0000000000000004",answer["sources"])
        self.assertNotIn("小林".encode(),memory._file(self.owner).read_bytes())
        self.assertIsNone(memory.recall(self.lab,"我今天要去公园。"))
        self.lab.day.path(self.now).unlink()
        earlier = memory.recall(self.lab,"小林说过什么？")
        self.assertNotIn("风筝",earlier["text"])
        self.assertIn("图书馆",earlier["text"])

    def test_guest_correction_does_not_enroll_as_owner(self):
        pid = self.guest()
        view=memory.change(self.owner,dict(op="incorrect",scope=self.owner,id=pid,
            uid="0000000000000002",date=self.now.date().isoformat()))
        self.assertNotIn("0000000000000002",view["stars"])
        self.assertNotIn("图书馆",memory.recall(self.lab,"发言者A聊过什么")["text"])
        self.restart()
        self.assertNotEqual(self.add(3,self.a,.11)[0],pid)

    def test_unrelated_pairing_and_clear(self):
        pid=self.guest()
        with self.assertRaises(ValueError):
            memory.change(self.owner,dict(op="rename",scope="other",id=pid,name="朋友"))
        self.assertFalse(memory.change("other",dict(op="view"))["stars"])
        memory.clear(self.owner,True)
        self.assertFalse(memory.change(self.owner,dict(op="view"))["stars"])
        self.assertIsNone(memory.recall(self.lab,"发言者A聊过什么"))

    def test_corrupted_profile_is_not_replaced(self):
        memory._file(self.owner).write_bytes(b"bad")
        with self.assertRaises(Exception):
            self.add(1,self.me,.88)
        self.assertEqual(memory._file(self.owner).read_bytes(),b"bad")


    def test_bounded_owner_learning_keeps_adapting(self):
        for i in range(1,16):
            self.add(i,self.me,.89)
        self.assertEqual(len(memory.change(self.owner,dict(op="view"))["stars"]),1)
        self.engine = SimpleNamespace(np=np,unit=lambda v:v/np.linalg.norm(v))
        self.restart()
        for i in range(15):
            vector = np.zeros(16,dtype="<f4")
            vector[0],vector[i+1] = .85,.527
            if i==0:
                memory.clear(self.owner,True)
            self.add(i+20,vector,.85)
        stars = memory.change(self.owner,dict(op="view"))["stars"]
        self.assertEqual(len(stars),12)
        self.assertIn(f"{34:016x}",stars)
        self.assertNotIn(f"{20:016x}",stars)

    def test_stable_id_is_not_downgraded_by_session_only_updates(self):
        pid=self.guest()
        self.restart()
        self.assertEqual(self.add(3,self.a,.4)[0],pid)
        _,changes,_=self.add(4,.92*self.a+.392*self.c,.36)
        self.assertFalse(changes)

    def test_withdrawal_requires_another_independent_pair(self):
        pid=self.guest()
        memory.change(self.owner,dict(op="withdraw",scope=self.owner,id=pid,uid="0000000000000002"))
        self.restart()
        self.assertNotEqual(self.add(3,self.a,.14)[0],pid)
        self.assertEqual(self.add(4,.92*self.a+.392*self.c,.15)[0],pid)

    def test_no_star_without_successful_save(self):
        with patch.object(memory,"_write",side_effect=OSError()):
            with self.assertRaises(OSError):
                self.add(1,self.me,.93)
        self.assertFalse(memory.change(self.owner,dict(op="view"))["stars"])

    def test_short_consensus_requires_two_saved_samples_and_margin(self):
        brief=live.Sample(self.me,.74,.6,-20)
        self.assertEqual(memory._winner({"self":[.75,.71]},brief),"self")
        self.assertEqual(memory._winner({"self":[.80]},brief),"")
        self.assertEqual(memory._winner({"self":[.75,.71],"other":[.68,.67]},brief),"")
        self.assertEqual(memory._winner({"self":[.75,.71]},live.Sample(self.me,.4,.6,-20)),"")
