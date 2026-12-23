package top.xinmatrix.secretarylab;

import android.content.*;
import android.os.Bundle;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.text.DateFormat;
import java.util.Date;
import javax.net.ssl.*;
import org.json.*;

final class Sync {
    static void send(LocalPage page,JSONObject item) {
        android.app.AlertDialog dialog=new android.app.AlertDialog.Builder(page)
            .setTitle("把这一条存到电脑？")
            .setMessage(item.optString("text")+"\n\n同时保存来源和时间，替换这条内容的旧版本。")
            .setNegativeButton("取消",null)
            .setPositiveButton("保存",(d,w) -> {
                if (!Assistant.unlocked(page)) return;
                Assistant.NETWORK.execute(() -> {
                    String msg;
                    try { msg=transfer(page,item); }
                    catch (Exception e) { msg="没能确认保存，请检查电脑连接。"; }
                    String result=msg;
                    page.runOnUiThread(() -> {
                        if (!page.isFinishing()) Toast.makeText(page,result,Toast.LENGTH_LONG).show();
                    });
                });
            }).create();
        dialog.getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
    }

    private static String transfer(android.content.Context c,JSONObject item) throws Exception {
        boolean current=false;
        JSONArray all=new NoteStore(c).load();
        for (int i=0;i<all.length();i++) {
            if (all.getJSONObject(i).toString().equals(item.toString())) current=true;
        }
        if (!current) return "本机记录已变动，请重新选择";
        try (SSLSocket socket=Peer.connect(c,unused -> {})) {
            BufferedReader reader=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
            OutputStream out=socket.getOutputStream();
            String ack=Peer.authenticate(reader,out,"memory/1");
            if ("WAIT".equals(ack)) return "请稍后再试";
            if ("DISABLED".equals(ack)) return "电脑未开启记忆接收";
            if ("BUSY".equals(ack)) return "电脑正忙，请稍后重试";
            if (!"READY memory/1".equals(ack)) return "连接失败，未发送";
            JSONObject selectedFields = new JSONObject();
            for (String name : new String[]{"id","revision","confirmed","source","text"})
                selectedFields.put(name,item.get(name));
            out.write((selectedFields.toString()+"\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
            String reply=reader.readLine();
            String suffix=" "+item.getString("id")+" "+item.getInt("revision");
            if (("SAVED"+suffix).equals(reply)) return "电脑已加密保存";
            if (("EXISTS"+suffix).equals(reply)) return "电脑已有此版本，未重复保存";
            if (("UPDATED"+suffix).equals(reply)) return "电脑已加密更新";
            if (("DELETED"+suffix).equals(reply)) return "电脑上已经删除了这条内容";
            if (("CONFLICT"+suffix).equals(reply)) return "版本冲突，未覆盖电脑记录";
            if ("INVALID".equals(reply)) return "记录格式不受支持";
            if ("STORAGE".equals(reply)) return "电脑存储验证失败，请检查空间和权限";
            return "没有收到回复，可以再试一次";
        }
    }

}
