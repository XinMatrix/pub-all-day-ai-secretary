"""Use the Android route selector directly. No real endpoints or Android SDK required."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK required")
class RelayDefaults(unittest.TestCase):
    def test_upgrade_override_and_no_downgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            check = root / "RouteCheck.java"
            check.write_text("""
package top.xinmatrix.secretarylab;

import java.io.IOException;

class RouteCheck {
    public static void main(String[] args) throws Exception {
        String base="relay.invalid:1234", other="moved.invalid:65535";
        // Upgrading from an unset preference or the former 'home' action.
        assert base.equals(RelayRoute.choose(base,null));
        assert base.equals(RelayRoute.choose(base,""));
        assert other.equals(RelayRoute.choose(base,RelayRoute.invitation(base,other)));
        assert other.equals(RelayRoute.choose(null,other));
        assert RelayRoute.choose(null,"").isEmpty();
        assert RelayRoute.invitation(null,"home").isEmpty();
        try {
            RelayRoute.invitation(base,"home");
            throw new AssertionError("LAN downgrade");
        } catch(IOException expected) {}
        for(String bad:new String[]{"","x:0","x:-1","x:65536","x:9/path","https://x:9",
                "x:9?token","user@x:9","x:9\\\\n","home",":9","x:9999999999999"}) {
            try {
                RelayRoute.choose(bad,"");
                throw new AssertionError("Invalid default accepted");
            } catch(IOException expected) {}
            if(!bad.isEmpty()) try {
                RelayRoute.choose(base,bad);
                throw new AssertionError("Invalid saved relay accepted");
            } catch(IOException expected) {}
        }
    }
}
""", encoding="utf-8")
            source = Path(__file__).with_name("RelayRoute.java")
            subprocess.run(["javac", "-encoding", "UTF-8", "-d", folder, str(source), str(check)],
                           check=True, timeout=60)
            subprocess.run(["java", "-ea", "-cp", folder, "top.xinmatrix.secretarylab.RouteCheck"],
                           check=True, timeout=30)
