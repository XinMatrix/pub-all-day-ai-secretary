package top.xinmatrix.secretarylab;

import android.os.Bundle;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;
import javax.net.ssl.SSLSocket;
import org.json.*;

/** Read-only list of the PC documents searchable from this paired phone (S10). */
public class PcDocumentsPage extends LocalPage {
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();
    private LinearLayout body;
    private TextView status;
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
            case "DISABLED": return "电脑未开启文档目录（--document-dir）。";
            case "FAIL": return "没有通过配对验证，请重新连接电脑。";
            case "INVALID": return "请求格式不符合要求。";
            case "STORAGE": return "电脑读取文档目录失败。";
            default: return null;
        }
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column, "电脑文档", 26);
        label(column, "这里只列出当前配对手机可查的电脑文档（标题、页数、日期），不显示正文，也不能在手机上修改。要问内容请在齿轮 → 查文档 里输入问题。", 14);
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
            try { reply = call(this, "document-list/1", new JSONObject().put("limit", 50)); }
            catch (Exception e) { reply = null; }
            String error = message(reply);
            JSONObject data = null;
            if (error == null) {
                try { data = new JSONObject(reply); }
                catch (JSONException e) { error = "电脑回复格式异常。"; }
            }
            final String problem = error;
            final JSONObject result = data;
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                busy = false;
                if (problem != null) { status.setText(problem); return; }
                render(result);
            });
        });
    }

    private void render(JSONObject data) {
        if (data == null) return;
        body.removeAllViews();
        JSONArray docs = data.optJSONArray("documents");
        if (docs == null || docs.length() == 0) {
            status.setText("电脑上还没有当前手机可查的文档。");
            return;
        }
        status.setText("共 " + docs.length() + " 份文档 · " + data.optInt("pages", 0) + " 页"); 
        for (int i = 0; i < docs.length(); i++) {
            JSONObject doc = docs.optJSONObject(i);
            if (doc == null) continue;
            LinearLayout box = card("", "");
            label(box, doc.optString("title"), 18);
            String at = doc.optString("at", "").replace("T", " ");
            if (at.length() > 16) at = at.substring(0, 16);
            label(box, doc.optInt("pages", 0) + " 页 · " + at, 14);
        }
    }
}
