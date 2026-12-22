package top.xinmatrix.secretarylab;

import android.app.AlertDialog;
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
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();
    private static final int LIMIT = 100;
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
        label(column, "本机记忆", 26);
        label(column, "手动记录物品、用途和位置。保留到你确认删除，最多 100 条。仅本机加密保存，没有备份或二次解锁，卸载会丢失。请先用虚构内容测试。", 15);
        add = button(column, "新建或粘贴备忘录", v -> edit(-1));
        search = field("搜索内容，如「保暖」", 80);
        search.setSingleLine();
        column.addView(search, -1, -2);
        search.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            public void afterTextChanged(Editable s) { render(); }
        });
        message = label(column, "", 14);
        fixed = column.getChildCount();
        exchange(null);
    }

    // Serialize operations and check the last displayed version before replacing the notebook.
    private void exchange(JSONArray changed) {
        busy = true;
        add.setEnabled(false);
        message.setText(changed == null ? "正在读取…" : "正在保存…");
        String prior = items == null ? null : items.toString();
        IO.execute(() -> {
            try {
                NoteStore store = new NoteStore(getApplicationContext());
                JSONArray latest = store.load();
                boolean stale = changed != null && !latest.toString().equals(prior);
                if (changed != null && !stale) store.save(changed);
                JSONArray next = changed == null || stale ? latest : changed;
                runOnUiThread(() -> {
                    if (isDestroyed() || isFinishing()) return;
                    busy = false;
                    items = next;
                    if (changed != null) search.setText("");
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
        add.setEnabled(items.length() < LIMIT);
        String query = search.getText().toString().trim().toLowerCase(Locale.ROOT);
        int count = 0;
        for (int i = items.length() - 1; i >= 0; --i) {
            JSONObject item = items.optJSONObject(i);
            String text = item.optString("text");
            if (!text.toLowerCase(Locale.ROOT).contains(query)) continue;
            count++;
            final int index = i;
            String time = DateFormat.getDateTimeInstance().format(new Date(item.optLong("confirmed")));
            LinearLayout box = card("手动记录", "最后确认  ·  " + time);
            label(box, text, 16);
            button(box, "更正", v -> { if (!busy) edit(index); });
            button(box, "删除", v -> { if (!busy) confirm(index, null); });
        }
        message.setText("显示 " + count + " 条  ·  共 " + items.length() + " 条" +
            (items.length() >= LIMIT ? "  ·  已达上限" : ""));
    }

    private void edit(int index) {
        EditText input = field("例如：保暖耳罩放在玄关第二格", 500);
        input.setMinLines(3);
        if (index >= 0) input.setText(items.optJSONObject(index).optString("text"));
        AlertDialog dialog = new AlertDialog.Builder(this)
            .setTitle(index < 0 ? "手动记录 · 最多 500 字" : "更正记录 · 最多 500 字")
            .setView(input).setNegativeButton("取消", null)
            .setPositiveButton("核对", null).create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String text = input.getText().toString().trim();
            if (text.isEmpty()) { input.setError("内容不能为空"); return; }
            dialog.dismiss();
            confirm(index, text);
        });
    }

    private void confirm(int index, String text) {
        boolean remove = text == null;
        AlertDialog dialog = new AlertDialog.Builder(this)
            .setTitle(remove ? "确认删除这条记录？无法撤销" :
                index < 0 ? "确认仅在本机保存？" : "确认覆盖原记录？")
            .setMessage(remove ? items.optJSONObject(index).optString("text") : text)
            .setNegativeButton("取消", null)
            .setPositiveButton(remove ? "确认删除" : "确认保存", (d,w) -> {
                if (busy) return;
                try {
                    JSONArray changed = new JSONArray(items.toString());
                    if (index >= 0) changed.remove(index);
                    if (!remove) changed.put(new JSONObject().put("text", text)
                        .put("source", "manual").put("confirmed", System.currentTimeMillis()));
                    exchange(changed);
                } catch (JSONException e) { message.setText("内容格式异常，未写入"); }
            }).create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
    }
}
