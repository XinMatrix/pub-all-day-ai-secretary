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
    private static final int PAGE = 12;
    private int visible = PAGE;
    private TextView message;
    private EditText search;
    private Button add;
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
        label(column, "个人记忆", 26);
        label(column, "本机加密 · 最多 500 条。只发送你确认的条目。卸载会丢失本机记录，解锁手机后可查看。", 15);
        add = button(column, "新建或粘贴备忘录", v -> edit(-1));
        search = field("搜索内容或来源", 80);
        search.setSingleLine();
        column.addView(search, -1, -2);
        search.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            public void afterTextChanged(Editable s) { visible=PAGE; render(); }
        });
        if (focus!=null) button(column,"显示全部记忆",v -> {focus=null; render();});
        message = label(column, "", 14);
        fixed = column.getChildCount();
        exchange(null);
    }

    @Override protected void onResume() {
        super.onResume();
        if (items!=null && !busy) exchange(null);
    }

    // Serialize operations and check the last displayed version before replacing the notebook.
    private void exchange(JSONArray changed) {
        busy = true;
        add.setEnabled(false);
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
                        Assistant.last="";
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
                    if (changed != null) { focus=null; search.setText(""); }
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
        add.setEnabled(items.length() < NoteStore.LIMIT);
        String query = search.getText().toString().trim().toLowerCase(Locale.ROOT);
        int count = 0;
        for (int i = items.length() - 1; i >= 0; --i) {
            JSONObject item = items.optJSONObject(i);
            String text = item.optString("text");
            String id=item.optString("id");
            String origin=Sync.source(item.optString("source"));
            if (focus!=null && !focus.equals(id)) continue;
            JSONArray tags=item.optJSONArray("tags");
            String topics=tags==null?"":tags.toString();
            if (!(origin+" "+text+" "+topics).toLowerCase(Locale.ROOT).contains(query)) continue;
            count++;
            if (count>visible) continue;
            final int index = i;
            String time = DateFormat.getDateTimeInstance().format(new Date(item.optLong("confirmed")));
            LinearLayout box = card(origin+"  ·  "+id.substring(0,6), "第 "+item.optInt("revision")+" 版  ·  "+time);
            label(box, text, 16);
            if (tags!=null) {
                StringBuilder hints=new StringBuilder();
                for (int n=0;n<tags.length();n++) hints.append(n==0?"主题  ":" · ").append(tags.optString(n));
                label(box,hints.toString(),14);
            }
            button(box,"预览并同步到电脑",v -> {
                if (!busy) startActivity(new Intent(this,Sync.class).putExtra("id",id));
            });
            long at=Reminder.when(this,id);
            if (at>System.currentTimeMillis()) {
                label(box,"计划提醒  ·  "+DateFormat.getDateTimeInstance().format(new Date(at)),14);
                button(box,"取消提醒",v -> { Reminder.cancel(this,id); render(); });
            } else {
                button(box,"设置提醒",v -> new AlertDialog.Builder(this)
                    .setTitle("本机一次性提醒").setMessage("通知隐藏正文，系统可能延迟。重启手机后需重新设置。")
                    .setNegativeButton("取消",null).setPositiveButton("选择时间",(d,w) ->
                        Reminder.choose(this,id,this::render)).show());
            }
            button(box, "更正", v -> { if (!busy) edit(index); });
            button(box, "删除", v -> { if (!busy) confirm(index, null, null); });
        }
        if (count>visible) button(column,"再显示 12 条",v -> {visible+=PAGE;render();});
        message.setText("匹配 " + count + " 条  ·  共 " + items.length() + " 条" +
            (items.length() >= NoteStore.LIMIT ? "  ·  已达上限" : ""));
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
