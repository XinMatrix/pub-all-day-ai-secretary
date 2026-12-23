package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.AlertDialog;
import android.content.Intent;
import android.os.*;
import android.provider.Settings;
import android.text.*;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.text.DateFormat;
import java.util.*;
import javax.net.ssl.SSLSocket;
import org.json.*;

public class Tasks extends LocalPage {
    private EditText pin, command;
    private TextView status, background, preview, remaining, answer;
    private Button ask, approve;
    private LinearLayout pending, list;
    private JSONObject shown;
    private int generation;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column,"任务中心",26);
        LinearLayout response=card("最近一次处理","本页答复只在进程中暂存，可随时隐藏");
        answer=label(response,"",16);
        background=label(response,"",14);
        button(response,"清空本次显示",v -> {Assistant.last=""; Assistant.background="";});
        LinearLayout secure=card("电脑  ·  "+Peer.host(this),"文字委托和确认写入需输入配对码。不会开启麦克风。");
        pin=pinField(secure);
        status=label(secure,"",15);
        pending=card("待确认的草稿","只在电脑私有目录加密保存，不发送。有效期约 3 分钟。");
        preview=label(pending,"",16);
        remaining=label(pending,"",14);
        approve=button(pending,"确认保存到电脑",v -> {
            JSONObject selected=shown;
            if (selected==null || selected!=Assistant.draft) return;
            new AlertDialog.Builder(this).setTitle("保存刚才预览的这份草稿？")
                .setMessage("只保存到绑定电脑，不对外发送。")
                .setNegativeButton("取消",null).setPositiveButton("确认写入",(d,w) -> submit(selected)).show();
        });
        button(pending,"放弃本次草稿",v -> {
            if (shown==Assistant.draft && !Assistant.sending) {
                Assistant.draft=null;
                Assistant.last="已放弃，未请求写入。";
            }
        });
        LinearLayout entry=card("文字委托","只发送本次输入，交给 DeepSeek 解析，按用量计费。可记事、查手机记忆、定时提醒、计算、查电脑工作盘空间和准备草稿。");
        command=new EditText(this);
        command.setHint("输入一项委托");
        command.setSaveEnabled(false);
        command.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        command.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        command.setFilters(new InputFilter[]{new InputFilter.LengthFilter(500)});
        entry.addView(command,-1,-2);
        ask=button(entry,"同意发送这段文字",v -> submit(null));
        tint(ask,GREEN,"#FFFFFF");
        LinearLayout box=card("待提醒","系统可能延迟送达。通知隐藏正文，重启后需重新设置。");
        button(box,"管理提醒通知",v -> {
            if (Build.VERSION.SDK_INT>=33 && !Preflight.granted(this,Manifest.permission.POST_NOTIFICATIONS))
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},82);
            else startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE,getPackageName()));
        });
        list=new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        box.addView(list,-1,-2);
        button(box,"刷新提醒",v -> refreshList());
        button(box,"查看全部记忆",v -> open(Notes.class));
    }

    private void refreshList() {
        int token=++generation;
        NoteStore.IO.execute(() -> {
            List<JSONObject> upcoming=new ArrayList<>();
            boolean valid=true;
            try {
                JSONArray rows=new NoteStore(this).identified();
                for (int i=0;i<rows.length();i++) {
                    JSONObject item=rows.getJSONObject(i);
                    long time=Reminder.when(this,item.getString("id"));
                    if (time>System.currentTimeMillis()) upcoming.add(item.put("time",time));
                }
                upcoming.sort(Comparator.comparingLong(a -> a.optLong("time")));
            } catch (Exception e) { valid=false; }
            boolean ok=valid;
            runOnUiThread(() -> {
                if (token!=generation || isDestroyed()) return;
                list.removeAllViews();
                if (!ok || upcoming.isEmpty()) label(list,ok?"暂无待提醒事项":"记忆库暂不可用",15);
                for (JSONObject row:upcoming) {
                    String stamp=DateFormat.getDateTimeInstance().format(new Date(row.optLong("time")));
                    button(list,stamp+"\n"+row.optString("text"),v ->
                        startActivity(new Intent(this,Notes.class).putExtra("focus",row.optString("id"))));
                }
            });
        });
    }

    private static void update(TextView view,String text) {
        if (!TextUtils.equals(view.getText(),text)) view.setText(text);
    }

    private final Runnable tick=new Runnable(){
        public void run() {
            String current=Assistant.last;
            if (!TextUtils.equals(current,answer.getTag() instanceof String ? (String)answer.getTag() : null)) {
                answer.setTag(current);
                answer.setText(current.isEmpty()?"等待委托":current);
                refreshList();
            }
            background.setVisibility(Assistant.background.isEmpty()?View.GONE:View.VISIBLE);
            status.setVisibility(Assistant.sending || status.length()>0?View.VISIBLE:View.GONE);
            update(background,Assistant.background.isEmpty()?"":"自动提取  ·  "+Assistant.background);
            shown=Assistant.draft;
            long left=Assistant.expiry-SystemClock.elapsedRealtime();
            if (shown!=null && left<=0 && !Assistant.sending) {
                shown=Assistant.draft=null;
                status.setText("草稿已过期，未确认保存。");
            }
            pending.setVisibility(shown==null?View.GONE:View.VISIBLE);
            if (shown!=null) {
                update(preview,shown.optString("body"));
                update(remaining,"剩余约 "+(Math.max(0,(left+9999)/10000)*10)+" 秒");
            } else update(preview,"");
            ask.setEnabled(!Assistant.sending);
            approve.setEnabled(!Assistant.sending);
            if (Assistant.sending) update(status,"等待电脑回执…");
            else if (status.getText().toString().equals("等待电脑回执…")) status.setText("");
            Assistant.UI.postDelayed(this,650);
        }
    };

    private void submit(JSONObject selected) {
        if (Assistant.sending) return;
        if (selected!=null && (selected!=Assistant.draft || SystemClock.elapsedRealtime()>=Assistant.expiry)) {
            status.setText("草稿已变化或过期，请重新核对。"); return;
        }
        if (pin.length()!=6) { pin.setError("请输入六位配对码"); scroll.smoothScrollTo(0,0); return; }
        String text=command.getText().toString().trim();
        if (selected==null && text.isEmpty()) {command.setError("需要输入文字");return;}
        String code=pin.getText().toString();
        pin.setText("");
        if (selected==null) command.setText("");
        Assistant.sending=true;
        Assistant.last="等待电脑处理…";
        scroll.smoothScrollTo(0,0);
        String mode=selected==null?"text/1":"confirm/1";
        Assistant.NETWORK.execute(() -> {
            try (SSLSocket socket=Peer.connect(this,unused -> {})) {
                socket.setSoTimeout(27000);
                OutputStream out=socket.getOutputStream();
                BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
                out.write((code+" "+mode+"\n").getBytes(StandardCharsets.US_ASCII));
                out.flush();
                String ack=in.readLine();
                if (!("READY "+mode).equals(ack)) {
                    Assistant.last="WAIT".equals(ack)?"配对过于频繁，请稍后再试。":
                        "BUSY".equals(ack)?"电脑正忙。":"NO_KEY".equals(ack)?"电脑未配置云端。":"未配对，请核对电脑版本和配对码。";
                    return;
                }
                JSONObject request=selected==null?new JSONObject().put("text",text):
                    new JSONObject().put("ticket",selected.getString("ticket"));
                out.write((request.toString()+"\n").getBytes(StandardCharsets.UTF_8));
                out.flush();
                String response=in.readLine();
                if (selected!=null) {
                    boolean saved="SAVED".equals(response);
                    Assistant.last=saved?"草稿已在电脑加密保存，未发送。":"EXPIRED".equals(response)?
                        "确认已过期，请核对电脑记录。":"写入未确认，请核对电脑后重试。";
                    if (saved && selected==Assistant.draft) Assistant.draft=null;
                } else {
                    Assistant.accept(this,new JSONObject(response),false,() -> true,null);
                }
            } catch (Exception e) { Assistant.last="未收到有效回执，请检查电脑和网络。"; }
            finally { Assistant.sending=false; }
        });
    }

    @Override protected void onResume() { super.onResume(); refreshList(); Assistant.UI.post(tick); }
    @Override protected void onPause() { Assistant.UI.removeCallbacks(tick); super.onPause(); }
}
