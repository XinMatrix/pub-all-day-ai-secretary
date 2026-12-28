"""Offline tests only. No desktop I/O and no model traffic."""
from dataclasses import replace
from unittest import TestCase,main
from unittest.mock import patch
from tray_window import Window,primary,checked,restore,transition
from tray_agent import summary

H=Window(21,7,'Qt51514QWindowIcon',(0,0,1600,900),False,False,True,True)
V=replace(H,shown=True)
M=replace(V,mini=True,maxi=False)
class TrayTests(TestCase):
    def test_sdk_registers_one_client(self):
        from tray_agent import patch as sdk_config
        cfg=sdk_config()
        clients=[item["name"] for op in cfg for item in op.get("insert",[])]
        self.assertEqual(clients,["@deepseek-ai/dsh-mcp-client"])
        self.assertTrue(all(op.get("disabled") for op in cfg if op.get("id","").startswith("tool-")))
        self.assertEqual(cfg[0]["config"]["mode"],"read-only")
    def test_notification_exact_title_and_preview(self):
        from tray_agent import complete_line
        prefix="明天下午三点到图书馆门口见"
        notice=dict(sender="测试甲",text=prefix+"…")
        row=dict(title=["测试甲"],last=[prefix+"带伞"])
        other=dict(title=["测试乙"],last=[prefix+"带伞"])
        for rows in ([row,other,other],[row],[row,row,dict(row,last=[prefix+"别带伞"])]):
            self.assertRaises(ValueError,complete_line,notice,rows)
        complete_line(notice,[row,row,other])
        self.assertEqual(notice["text"],prefix+"带伞")
    def test_stop_before_mcp_on_input(self):
        from tray_agent import broadcast, Sample
        with patch("tray_agent.windows_sample",return_value=Sample(2,601,0)),patch("tray_agent.judge") as run:
            self.assertRaises(PermissionError,broadcast,dict(tick=1,age=0))
            self.assertRaises(PermissionError,broadcast,dict(tick=2,age=1001))
            run.assert_not_called()
    def test_only_main_window(self):
        popup=replace(H,cls='Qt51514QWindowToolSaveBits')
        with patch('tray_window.weixin',return_value=[popup,H]):
            self.assertEqual(primary(),H)
        for rows in [[popup],[V,replace(V,handle=11)],[replace(V,usable=False)],[]]:
            with patch('tray_window.weixin',return_value=rows):
                self.assertRaises(RuntimeError,primary)
    def test_do_not_restore_new_instance(self):
        with patch('tray_window.primary',return_value=replace(V,pid=87)),patch('tray_window.transition') as action:
            self.assertRaises(RuntimeError,restore,H)
            action.assert_not_called()
    def test_preserve_original(self):
        for initial in [H,M]:
            with patch('tray_window.primary',return_value=V),patch('tray_window.transition',return_value=initial) as action:
                self.assertTrue(restore(initial))
                action.assert_called_once_with(V,initial.mode)
        with patch('tray_window.primary',return_value=V),patch('tray_window.transition') as action:
            self.assertTrue(restore(V))
            action.assert_not_called()
    def test_no_reused_observation(self):
        with patch('tray_window.primary',return_value=V):
            self.assertRaises(RuntimeError,transition,H,'show')
            self.assertRaises(ValueError,transition,V,'close')
    def test_ocr_no_content_disclosure(self):
        a=dict(title=['测试窗口'],last=['abc123','01:23','abc123'])
        r=summary([a,a,a])
        self.assertTrue(r['read'])
        self.assertEqual((r['chars'],r['lines']),(6,1))
        self.assertNotIn('abc123',str(r))
        self.assertNotIn('测试窗口',str(r))
        self.assertFalse(summary([a])['read'])
        self.assertFalse(summary([a,dict(a,title=['另一窗口'])])['read'])
        self.assertFalse(summary([a,dict(a,last=['different'])])['read'])
if __name__=='__main__':main()
