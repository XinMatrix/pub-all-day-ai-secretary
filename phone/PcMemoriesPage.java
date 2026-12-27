package top.xinmatrix.secretarylab;

import android.app.AlertDialog;
import android.os.Bundle;
import android.text.InputFilter;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;
import javax.net.ssl.SSLSocket;
import org.json.*;

/** Manage the PC's copies of long-term memory for this paired phone (S6). */
public class PcMemoriesPage extends LocalPage {
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();
    private LinearLayout body;
    private TextView status;
    private JSONArray items;
    private boolean busy;

    private static String call(android.content.Context c, String mode, JSONObject request) throws Exception {
        try (SSLSocket socket = Peer.connect(c, unused -> {})) {
            socket.setSoTimeout(20000);
            BufferedReader in = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8));
            OutputStream out = socket.getOutputStream();
            String ack = Peer.authenticate(in, out, mode);
            if ("WAIT".equals(ack)) return "WAIT";
            if ("BUSY".equals(ack)) return "BUSY";
            if ("DISABLED".equals(ack)) return "DISABLED";
            if ("FAIL".equals(ack)) return "FAIL";
            if (!("READY " + mode).equals(ack)) return "FAIL";
            out.write((request.toString() + "\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
            return in.readLine();
        }
    }

    private static String message(String reply) {
        if (reply == null) return "没有收到电脑回复，请稍后再试。";
        switch (reply) {
            case "WAIT": return "请稍后再试。";
            case "BUSY": return "电脑正忙，请稍后再试。";
            case "DISABLED": return "电脑未开启记忆库。";
            case "FAIL": return "没有通过配对验证，请重新连接电脑。";
            case "INVALID": return "内容格式不符合要求，未写入。";
            case "DENIED": return "这条记录不属于当前配对的手机，已拒绝。";
            case "NOT_FOUND": return "这条记录不存在或已被遗忘。";
            case "STORAGE": return "电脑存储失败，未写入。";
            default: return null;
        }
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column, "电脑记忆", 26);
        label(column, "这里只显示当前配对手机在电脑上的长期记忆副本。可更正或遗忘；更正会生成新版本，遗忘后旧版本不会复活。", 14);
        status = label(column, "正在读取…", 14);
        body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        column.addView(body);
        load();
    }

    @Override protected void onResume() { super.onResume(); if (body != null) load(); }

    private void load() {
        if (busy) return;
        busy = true;
        status.setText("正在读取…");
        IO.execute(() -> {
            String reply;
            try { reply = call(this, "memory-list/1", new JSONObject().put("limit", 50)); }
            catch (Exception e) { reply = null; }
            String error = message(reply);
            JSONArray rows = null;
            if (error == null) {
                try {
                    JSONObject data = new JSONObject(reply);
                    rows = data.optJSONArray("items");
                } catch (JSONException e) { error = "电脑回复格式异常。"; }
            }
            final String problem = error;
            final JSONArray result = rows;
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                busy = false;
                if (problem != null) { status.setText(problem); return; }
                items = result;
                render();
            });
        });
    }

    private void render() {
        if (items == null) return;
        body.removeAllViews();
        if (items.length() == 0) { status.setText("电脑上还没有当前手机的记忆。"); return; }
        String focus=getIntent().getStringExtra("memoryId");
        int wanted=getIntent().getIntExtra("revision",0);
        status.setText(focus==null?"共 " + items.length() + " 条 · 电脑加密保存":"引用的记忆已不在当前记忆库中。");
        for (int i = 0; i < items.length(); i++) {
            JSONObject item = items.optJSONObject(i);
            if (item == null) continue;
            final String id = item.optString("id");
            final String text = item.optString("text");
            LinearLayout box = card("", "");
            if(id.equals(focus)) {
                boolean same=wanted==item.optInt("revision",1);
                String note=same?"这条回答引用的记忆":"记忆已更新 · 以下是当前版本";
                status.setText(note);
                label(box,note,14).setTextColor(android.graphics.Color.parseColor(ACCENT));
                box.setBackground(surface("#393052",20));
                scroll.post(()->scroll.scrollTo(0,Math.max(0,body.getTop()+box.getTop()-dp(16))));
            }
            label(box, text, 18);
            label(box, "第 " + item.optInt("revision", 1) + " 版 · 来源 " + source(item.optString("source")), 14);
            button(box, "更正", v -> { if (!busy) edit(id, text); });
            button(box, "遗忘", v -> { if (!busy) confirm(id, text); });
        }
    }

    private static String source(String s) {
        if ("manual".equals(s)) return "手动";
        if ("voice".equals(s)) return "语音";
        if ("memo".equals(s)) return "备忘录";
        if ("text".equals(s)) return "文字委托";
        if ("auto".equals(s)) return "自动提取";
        return s == null || s.isEmpty() ? "未知" : s;
    }

    private void edit(String id, String oldText) {
        EditText input = new EditText(this);
        input.setHint("输入更正后的内容");
        input.setMaxLines(6);
        input.setSaveEnabled(false);
        input.setText(oldText);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(500)});
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("更正电脑上的这条记忆？")
            .setMessage("会生成新版本；手机里的记录和电脑旧版本不会被改写。")
            .setView(input).setNegativeButton("取消", null).setPositiveButton("保存", null).create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String value = input.getText().toString().trim();
            if (value.isEmpty()) { input.setError("内容不能为空"); return; }
            dialog.dismiss();
            try {
                submit("memory-correct/1", new JSONObject().put("id", id).put("text", value));
            } catch (JSONException e) { status.setText("内容格式异常，未写入。"); }
        });
    }

    private void confirm(String id, String text) {
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("遗忘电脑上的这条记忆？")
            .setMessage(text + "\n\n电脑会删除正文并留下墓碑；手机里的记录不受影响。")
            .setNegativeButton("取消", null)
            .setPositiveButton("确认遗忘", null).create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            try {
                dialog.dismiss();
                submit("memory-forget/1", new JSONObject().put("id", id));
            } catch (JSONException e) { status.setText("内容格式异常，未写入。"); }
        });
    }

    private void submit(String mode, JSONObject request) {
        if (busy) return;
        busy = true;
        status.setText("正在保存…");
        IO.execute(() -> {
            String reply;
            try { reply = call(this, mode, request); }
            catch (Exception e) { reply = null; }
            final String problem = message(reply);
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                busy = false;
                if (problem != null) { status.setText(problem); return; }
                Toast.makeText(this, "已处理", Toast.LENGTH_SHORT).show();
                load();
            });
        });
    }
}
