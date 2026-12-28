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
        SpeechLog.append(c,false,selected==null?text:"确认保存草稿",true);
        if(readOnly) Assistant.display(turn,"正在查找资料…",null);
        Assistant.NETWORK.execute(() -> {
            try (SSLSocket socket=Peer.connect(c,unused -> {})) {
                socket.setSoTimeout(27000);
                OutputStream out=socket.getOutputStream();
                BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
                String ack=Peer.authenticate(in,out,mode);
                if (!("READY "+mode).equals(ack)) {
                    show(c,turn,"BUSY".equals(ack)?"电脑正忙，请稍后再试。":"电脑还没准备好，请检查连接。");
                    return;
                }
                JSONObject request=selected==null?new JSONObject().put("text",text):
                    new JSONObject().put("ticket",selected.getString("ticket"));
                out.write((request.toString()+"\n").getBytes(StandardCharsets.UTF_8));
                out.flush();
                String response=in.readLine();
                if (selected!=null) {
                    String ticket=selected.optString("ticket","");
                    String receipt="SAVED".equals(response)?"已存到电脑，未发送。回执 "+receipt(ticket)
                        :"EXPIRED".equals(response)?"确认已过期，无法核实之前是否保存。请先核对电脑草稿。回执 "+receipt(ticket)
                        :"UNCERTAIN".equals(response)?"保存结果不确定，请到电脑核对草稿。回执 "+receipt(ticket)
                        :"没收到保存结果，请先核对电脑草稿。回执 "+receipt(ticket);
                    Assistant.UI.post(() -> {
                        if (selected!=Assistant.draft) return;
                        if ("SAVED".equals(response) || "EXPIRED".equals(response)) Assistant.draft=null;
                        SpeechLog.append(c,true,receipt,true);
                        Assistant.display(turn,receipt,null);
                        Assistant.inHistory=Assistant.draft==null;
                    });
                } else if (turn==Assistant.screen) {
                    Assistant.accept(c,new JSONObject(response),false,() -> turn==Assistant.screen,null);
                }
            } catch (Exception e) {
                show(c,turn,selected==null?"暂时联系不上电脑，请稍后再试。":
                    "没收到保存结果。请先核对电脑草稿，回执 "+receipt(selected.optString("ticket","")));
            }
            finally { Assistant.sending=false; }
        });
    }

    /** Same first-16-hex SHA-256 hash the computer writes to the tool audit log. */
    static String receipt(String ticket) {
        try {
            byte[] d=java.security.MessageDigest.getInstance("SHA-256")
                .digest(ticket.getBytes(StandardCharsets.UTF_8));
            StringBuilder s=new StringBuilder();
            for(int i=0;i<8;i++) s.append(String.format("%02x",d[i]&255));
            return s.toString();
        } catch (Exception e) { return "（不可用）"; }
    }

    private static void show(android.content.Context c,long turn,String message) {
        SpeechLog.append(c,true,message,true);
        Assistant.UI.post(() -> {
            if(turn==Assistant.screen){
                Assistant.display(turn,message,null);
                Assistant.inHistory=true;
            }
        });
    }
}
