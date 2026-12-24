package top.xinmatrix.secretarylab;

import java.io.*;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.SSLSocket;
import org.json.*;

final class Tasks {
    static void submit(android.content.Context c,String text,JSONObject selected) {
        submit(c,text,selected,false);
    }
    static void ask(android.content.Context c,String text) {
        submit(c,text,null,true);
    }
    private static void submit(android.content.Context c,String text,JSONObject selected,boolean readOnly) {
        if (Assistant.sending || !Assistant.unlocked(c)) return;
        if (selected!=null && (selected!=Assistant.draft || android.os.SystemClock.elapsedRealtime()>=Assistant.expiry)) return;
        if (selected==null) Assistant.clear();
        long turn=Assistant.screen;
        Assistant.sending=true;
        String mode=readOnly?"ask/1":selected==null?"text/1":"confirm/1";
        if(readOnly) Assistant.display(turn,"正在查找资料…",null);
        Assistant.NETWORK.execute(() -> {
            try (SSLSocket socket=Peer.connect(c,unused -> {})) {
                socket.setSoTimeout(27000);
                OutputStream out=socket.getOutputStream();
                BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
                String ack=Peer.authenticate(in,out,mode);
                if (!("READY "+mode).equals(ack)) {
                    show(turn,"BUSY".equals(ack)?"电脑正忙，请稍后再试。":"电脑还没准备好，请检查连接。");
                    return;
                }
                JSONObject request=selected==null?new JSONObject().put("text",text):
                    new JSONObject().put("ticket",selected.getString("ticket"));
                out.write((request.toString()+"\n").getBytes(StandardCharsets.UTF_8));
                out.flush();
                String response=in.readLine();
                if (selected!=null) {
                    boolean saved="SAVED".equals(response);
                    Assistant.UI.post(() -> {
                        if (selected!=Assistant.draft) return;
                        Assistant.draft=null;
                        Assistant.display(turn,saved?"已存到电脑，未发送。":"没能确认保存，请在电脑上查看。",null);
                    });
                } else if (turn==Assistant.screen) {
                    Assistant.accept(c,new JSONObject(response),false,() -> turn==Assistant.screen,null);
                }
            } catch (Exception e) { show(turn,"暂时联系不上电脑，请稍后再试。"); }
            finally { Assistant.sending=false; }
        });
    }

    private static void show(long turn,String message) {
        Assistant.UI.post(() -> Assistant.display(turn,message,null));
    }
}
