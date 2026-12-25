package top.xinmatrix.secretarylab;

import android.app.AlertDialog;
import android.content.Intent;
import android.os.Bundle;
import android.widget.*;
import java.text.DateFormat;
import java.util.*;
import org.json.*;

/** Local memory management: list, correct, forget or sync device-local notes. */
public class MemoriesPage extends LocalPage {
    private LinearLayout body;
    private TextView status;
    private JSONArray items;
    private boolean busy;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column,"记忆管理",26);
        label(column,"这些是只保存在手机里的记录。可更正、删除或存到电脑；电脑上的副本需在电脑端单独管理。",14);
        status=label(column,"正在读取…",14);
        body=new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        column.addView(body);
        load();
    }

    @Override protected void onResume() { super.onResume(); if(body!=null) load(); }

    private void load() {
        if(busy) return;
        busy=true;
        NoteStore.IO.execute(() -> {
            try {
                JSONArray latest=new NoteStore(getApplicationContext()).identified();
                runOnUiThread(() -> {
                    if(isFinishing()||isDestroyed()) return;
                    busy=false; items=latest; render();
                });
            } catch(Exception e) {
                runOnUiThread(() -> { busy=false; if(status!=null) status.setText("读取失败，请返回重试。"); });
            }
        });
    }

    private void render() {
        if(busy || items==null) return;
        body.removeAllViews();
        if(items.length()==0) { status.setText("手机里还没有本机记录。"); return; }
        status.setText("共 "+items.length()+" 条 · 本机加密保存");
        for(int i=items.length()-1;i>=0;i--) {
            JSONObject item=items.optJSONObject(i);
            if(item==null) continue;
            final int index=i;
            LinearLayout box=card("","");
            label(box,item.optString("text"),18);
            long at=item.optLong("confirmed",System.currentTimeMillis());
            label(box,DateFormat.getDateTimeInstance().format(new Date(at))+" · 来源 "+source(item.optString("source")),14);
            button(box,"存到电脑",v -> { if(!busy) Sync.send(this,item); });
            button(box,"更正",v -> { if(!busy) startActivity(new Intent(this,Notes.class).putExtra("focus",item.optString("id"))); });
            button(box,"删除",v -> { if(!busy) confirm(index); });
        }
    }

    private static String source(String s) {
        if("manual".equals(s)) return "手动";
        if("voice".equals(s)) return "语音";
        if("memo".equals(s)) return "备忘录";
        if("text".equals(s)) return "文字";
        return s==null||s.isEmpty()?"未知":s;
    }

    private void confirm(int index) {
        JSONObject item=items.optJSONObject(index);
        if(item==null) return;
        new AlertDialog.Builder(this).setTitle("删除本机记录与提醒？")
            .setMessage(item.optString("text")+"\n\n电脑副本不受影响。")
            .setNegativeButton("取消",null).setPositiveButton("确认删除",(d,w) -> remove(index)).show();
    }

    private void remove(int index) {
        if(busy) return;
        busy=true;
        String prior=items.toString();
        NoteStore.IO.execute(() -> {
            try {
                NoteStore store=new NoteStore(getApplicationContext());
                JSONArray latest=store.identified();
                if(!latest.toString().equals(prior)) {
                    runOnUiThread(() -> { busy=false; load(); });
                    return;
                }
                JSONArray changed=new JSONArray(prior);
                String id=changed.getJSONObject(index).optString("id");
                changed.remove(index);
                store.save(changed);
                Reminder.cancel(getApplicationContext(),id);
                runOnUiThread(() -> {
                    if(isFinishing()||isDestroyed()) return;
                    busy=false; items=changed; render();
                    Toast.makeText(this,"已删除",Toast.LENGTH_SHORT).show();
                });
            } catch(Exception e) {
                runOnUiThread(() -> { busy=false; status.setText("删除失败，未写入。"); });
            }
        });
    }
}
