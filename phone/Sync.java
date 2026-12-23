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

public class Sync extends LocalPage {
    private TextView status;
    private Button send;
    private EditText pin;
    private JSONObject selected;
    private int fixed;
    private boolean sending;

    static String source(String s) {
        switch(s) {
            case "calendar": return "日历";
            case "contact": return "联系人";
            case "photo": return "照片信息";
            case "video": return "视频信息";
            case "alarm": return "闹钟";
            case "location": return "粗略位置";
            case "memo": return "备忘录";
            case "notification": return "通知摘录";
            case "voice": return "语音委托";
            case "auto": return "自动提取";
            case "text": return "文字委托";
            case "reminder": return "提醒";
            default: return "手动记录";
        }
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        String id = getIntent().getStringExtra("id");
        label(column, id == null ? "同步记录" : "发送前核对", 26);
        label(column, "目标电脑  ·  "+Peer.host(this)+"\n仅发送所选文字、来源、编号、版本和确认时间。电脑加密保存，更新会覆盖同编号旧版。不发云端，不开启收音。", 15);
        if (id == null) {
            button(column, "去个人记忆选择一条", v -> open(Notes.class));
        } else {
            LinearLayout box = card("本次仅发送这一条","");
            status = label(box,"正在核对本机记录…",16);
            pin = pinField(box);
            send = button(box,"确认并发送到电脑",v -> submit());
            tint(send,GREEN,"#FFFFFF");
            send.setEnabled(false);
            TextView preview = status;
            status = label(box,"",15);
            NoteStore.IO.execute(() -> {
                try {
                    JSONArray all = new NoteStore(this).load();
                    for (int i=0;i<all.length();i++) {
                        JSONObject item = all.getJSONObject(i);
                        if (!item.getString("id").equals(id)) continue;
                        String text = source(item.getString("source"))+" · 第 "+item.getInt("revision")+" 版\n"+
                            DateFormat.getDateTimeInstance().format(new Date(item.getLong("confirmed")))+"\n\n"+item.getString("text");
                        runOnUiThread(() -> {
                            selected=item;
                            preview.setText(text);
                            send.setEnabled(true);
                        });
                        return;
                    }
                } catch (Exception ignored) {}
                runOnUiThread(() -> preview.setText("无法读取，请返回重新选择"));
            });
        }
        label(column,"最近 30 次  ·  不记录正文",14);
        fixed=column.getChildCount();
    }

    @Override protected void onResume() { super.onResume(); history(); }

    private SharedPreferences prefs() { return getSharedPreferences("receipts", MODE_PRIVATE); }
    private JSONArray recent() {
        try { return new JSONArray(prefs().getString("list","[]")); }
        catch (JSONException e) { return new JSONArray(); }
    }

    private void history() {
        column.removeViews(fixed,column.getChildCount()-fixed);
        JSONArray a=recent();
        if (a.length()==0) label(column,"暂无同步记录",16);
        for (int i=a.length()-1;i>=0;i--) {
            JSONObject row=a.optJSONObject(i);
            if (row!=null) card(row.optString("result"),row.optString("meta"));
        }
    }

    private String transfer(JSONObject item, String code) throws Exception {
        boolean current=false;
        JSONArray all=new NoteStore(this).load();
        for (int i=0;i<all.length();i++) {
            if (all.getJSONObject(i).toString().equals(item.toString())) current=true;
        }
        if (!current) return "本机记录已变动，请重新选择";
        try (SSLSocket socket=Peer.connect(this,unused -> {})) {
            BufferedReader reader=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
            OutputStream out=socket.getOutputStream();
            out.write((code+" memory/1\n").getBytes(StandardCharsets.US_ASCII));
            out.flush();
            String ack=reader.readLine();
            if ("WAIT".equals(ack)) return "配对频繁，请稍后再试";
            if ("FAIL".equals(ack)) return "配对失败，请检查配对码和版本";
            if ("DISABLED".equals(ack)) return "电脑未开启记忆接收";
            if ("BUSY".equals(ack)) return "电脑正忙，请稍后重试";
            if (!"READY memory/1".equals(ack)) return "握手异常，未发送";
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
            if (("DELETED"+suffix).equals(reply)) return "电脑已删除此编号，拒绝重传";
            if (("CONFLICT"+suffix).equals(reply)) return "版本冲突，未覆盖电脑记录";
            if ("INVALID".equals(reply)) return "记录格式不受支持";
            if ("STORAGE".equals(reply)) return "电脑存储验证失败，请检查空间和权限";
            return "回执未确认，可重发同一版本";
        }
    }

    private void submit() {
        if (sending || selected==null) return;
        if (pin.length()!=6) { pin.setError("请输入六位配对码"); return; }
        String code=pin.getText().toString();
        pin.setText("");
        sending=true;
        send.setEnabled(false);
        status.setText("正在配对，等待电脑保存回执…");
        JSONObject snapshot=selected;
        NoteStore.IO.execute(() -> {
            String msg;
            try { msg=transfer(snapshot,code); }
            catch (SSLException | java.security.GeneralSecurityException e) { msg="安全连接失败，请核对电脑证书"; }
            catch (Exception e) { msg="未收到有效回执，请核对连接后重试"; }
            try {
                JSONArray rows=recent();
                if (rows.length()>=30) rows.remove(0);
                String meta=source(snapshot.optString("source"))+" · "+snapshot.optString("id").substring(0,6)
                    +" · 第 "+snapshot.optInt("revision")+" 版\n"+DateFormat.getDateTimeInstance().format(new Date());
                rows.put(new JSONObject().put("result",msg).put("meta",meta));
                if (!prefs().edit().putString("list",rows.toString()).commit()) msg+=" · 本机回执未保存";
            } catch (Exception e) { msg+=" · 本机回执未保存"; }
            String result=msg;
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                status.setText(result);
                send.setEnabled(true);
                sending=false;
                history();
            });
        });
    }
}
