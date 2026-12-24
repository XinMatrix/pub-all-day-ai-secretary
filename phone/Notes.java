package top.xinmatrix.secretarylab;

import android.app.AlertDialog;
import android.content.Intent;
import android.os.Bundle;
import android.text.*;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.*;
import java.text.DateFormat;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

public class Notes extends LocalPage {
    private String focus, imported;
    private TextView message;
    private int fixed;
    private JSONArray items;
    private boolean busy;

    private EditText field(String hint, int max) {
        EditText input = new EditText(this);
        input.setHint(hint);
        input.setSaveEnabled(false);
        input.setImportantForAutofill(android.view.View.IMPORTANT_FOR_AUTOFILL_NO);
        input.setImeOptions(EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(max)});
        return input;
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        focus = getIntent().getStringExtra("focus");
        imported = state==null ? getIntent().getStringExtra("draft") : null;
        getIntent().removeExtra("draft");
        if ((focus==null && imported==null) || !Assistant.unlocked(this)) { finish(); return; }
        label(column,focus==null?"记下这件事":"这件事",26);
        message = label(column, "", 14);
        fixed = column.getChildCount();
        exchange(null);
    }

    @Override protected void onStop() {
        super.onStop();
        finish();
    }

    // Serialize operations and check the last displayed version before replacing the notebook.
    private void exchange(JSONArray changed) {
        busy = true;
        message.setText(changed == null ? "正在读取…" : "正在保存…");
        String prior = items == null ? null : items.toString();
        NoteStore.IO.execute(() -> {
            try {
                NoteStore store = new NoteStore(getApplicationContext());
                JSONArray latest = store.identified();
                boolean stale = changed != null && !latest.toString().equals(prior);
                if (changed != null && !stale) {
                    store.save(changed);
                    if (changed.length()<latest.length()) {
                        Set<String> kept = new HashSet<>();
                        for (int j=0;j<changed.length();j++) kept.add(changed.getJSONObject(j).getString("id"));
                        for (int j=0;j<latest.length();j++) {
                            String id=latest.getJSONObject(j).getString("id");
                            if (!kept.contains(id)) Reminder.cancel(this,id);
                        }
                    }
                }
                JSONArray next = changed == null || stale ? latest : changed;
                runOnUiThread(() -> {
                    if (isDestroyed() || isFinishing()) return;
                    busy = false;
                    items = next;
                    if (changed!=null && !stale) {
                        Toast.makeText(this,changed.length()<latest.length()?"已删除":"已保存",Toast.LENGTH_SHORT).show();
                        finish();
                        return;
                    }
                    if (imported!=null && items.length()<NoteStore.LIMIT) {
                        String draft=imported;
                        imported=null;
                        edit(-1,draft);
                    }
                    render();
                    if (stale) message.setText("内容已变化，本次未写入。已刷新，请重新核对。");
                    if (changed != null) scroll.scrollTo(0, 0);
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (isDestroyed() || isFinishing()) return;
                    column.removeViews(fixed, column.getChildCount() - fixed);
                    message.setText("读写验证失败，已暂停操作。请返回重试，不要卸载或清除数据。");
                });
            }
        });
    }

    private void render() {
        if (busy || items == null) return;
        column.removeViews(fixed, column.getChildCount() - fixed);
        if (focus==null) {
            message.setText(items.length()>=NoteStore.LIMIT?"手机里存满了。":"");
            return;
        }
        for (int i=items.length()-1;i>=0;--i) {
            JSONObject item=items.optJSONObject(i);
            String id=item.optString("id");
            if (!focus.equals(id)) continue;
            final int index=i;
            LinearLayout box=card("","");
            label(box,item.optString("text"),18);
            button(box,"存到电脑",v -> { if (!busy) Sync.send(this,item); });
            long at=Reminder.when(this,id);
            if (at>System.currentTimeMillis()) {
                label(box,Schedule.label(Reminder.rule(this,id))+"提醒  ·  "+DateFormat.getDateTimeInstance().format(new Date(at)),14);
                button(box,"取消提醒",v -> { Reminder.cancel(this,id); render(); });
            } else {
                button(box,"设置提醒",v -> new AlertDialog.Builder(this)
                    .setTitle("本机一次性提醒").setMessage("通知隐藏正文，系统省电时可能延迟。")
                    .setNegativeButton("取消",null).setPositiveButton("选择时间",(d,w) ->
                        Reminder.choose(this,id,this::render)).show());
            }
            button(box, "更正", v -> { if (!busy) edit(index); });
            button(box, "删除", v -> { if (!busy) confirm(index, null, null); });
        }
        message.setText(fixed==column.getChildCount()?"这件事已删除。":"");
    }

    private void edit(int index) { edit(index,null); }

    private void edit(int index,String draft) {
        EditText input = field("输入需要记住的内容", 500);
        input.setMinLines(3);
        if (draft!=null) input.setText(draft);
        if (index >= 0) input.setText(items.optJSONObject(index).optString("text"));
        AlertDialog dialog = new AlertDialog.Builder(this)
            .setTitle(draft!=null ? "核对导入内容 · 最多 500 字" : index < 0 ? "手动记录 · 最多 500 字" : "更正记录 · 最多 500 字")
            .setView(input).setNegativeButton("取消", null)
            .setPositiveButton("核对", null).create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String text = input.getText().toString().trim();
            if (text.isEmpty()) { input.setError("内容不能为空"); return; }
            dialog.dismiss();
            confirm(index, text, draft==null ? "manual" : getIntent().getStringExtra("source"));
        });
    }

    private void confirm(int index, String text, String source) {
        boolean remove = text == null;
        AlertDialog dialog = new AlertDialog.Builder(this)
            .setTitle(remove ? "删除本机记录与提醒？电脑副本保留" :
                index < 0 ? "确认仅在本机保存？" : "更正本机记录？电脑副本暂不变")
            .setMessage(remove ? items.optJSONObject(index).optString("text") : text)
            .setNegativeButton("取消", null)
            .setPositiveButton(remove ? "确认删除" : "确认保存", (d,w) -> {
                if (busy) return;
                try {
                    JSONArray changed = new JSONArray(items.toString());
                    if (index >= 0) changed.remove(index);
                    JSONObject old=items.optJSONObject(index);
                    if (!remove) changed.put(new JSONObject().put("text", text)
                        .put("id",old==null ? NoteStore.newId() : old.getString("id"))
                        .put("revision",old==null ? 1 : old.getInt("revision")+1)
                        .put("source",old==null ? source : old.getString("source"))
                        .put("confirmed", System.currentTimeMillis()));
                    exchange(changed);
                } catch (JSONException e) { message.setText("内容格式异常，未写入"); }
            }).create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
    }
}
