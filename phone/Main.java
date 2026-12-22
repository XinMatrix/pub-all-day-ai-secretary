package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.os.*;
import android.text.*;
import android.view.*;
import android.widget.*;

public class Main extends Activity {
    private LinearLayout column;
    private TextView state, meter, log;
    private Button start;
    private EditText pin;
    private CheckBox cloud, archive;
    private Boolean recording;
    private static void update(TextView view, String text) {
        if (!TextUtils.equals(view.getText(), text)) view.setText(text);
    }
    private final Handler timer = new Handler(Looper.getMainLooper());
    private final Runnable refresh = new Runnable() {
        public void run() {
            update(state, Mic.state);
            update(meter, Mic.metrics);
            update(log, Mic.history());
            boolean active = Mic.active;
            if (recording == null || recording != active) {
                recording = active;
                pin.setEnabled(!active);
                cloud.setEnabled(!active);
                archive.setEnabled(!active);
                start.setText(active ? "停止收音" : "连接电脑并开始");
                start.setBackground(card(active ? "#A2372B" : "#12614E"));
                cloud.setChecked(active && Mic.cloudMode);
                archive.setChecked(active && Mic.recordMode);
            }
            timer.postDelayed(this, 450);
        }
    };
    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }
    private GradientDrawable card(String hex) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(Color.parseColor(hex));
        g.setCornerRadius(dp(14));
        return g;
    }
    private void add(View v, int gap) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(gap);
        column.addView(v, p);
    }
    private TextView line(String s, int size, int gap) {
        TextView label = new TextView(this);
        label.setText(s);
        label.setTextSize(size);
        label.setTextColor(Color.parseColor("#15382F"));
        label.setLineSpacing(dp(3), 1);
        add(label, gap);
        return label;
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        ScrollView scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.setBackgroundColor(Color.parseColor("#EFF3F0"));
        column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(22),dp(36),dp(22),dp(48));
        scroll.addView(column);
        setContentView(scroll);
        line("XinMatrix   /   80 号秘书",14,6);
        state = line("等待连接",27,8);
        state.setTypeface(Typeface.DEFAULT_BOLD);
        meter = line("等待电脑回执",15,10);
        meter.setBackground(card("#D8EDDF"));
        meter.setPadding(dp(16),dp(14),dp(16),dp(14));
        line("电脑上的六位配对码",14,18);
        pin = new EditText(this);
        pin.setHint("输入配对码");
        pin.setSaveEnabled(false);
        pin.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_VARIATION_PASSWORD);
        pin.setFilters(new InputFilter[]{new InputFilter.LengthFilter(6)});
        add(pin,4);
        archive = new CheckBox(this);
        archive.setText("持续记录到电脑 · 本轮最多 24 小时");
        archive.setSaveEnabled(false);
        add(archive,8);
        cloud = new CheckBox(this);
        cloud.setText("开启 DeepSeek 云端转写与唤醒问答");
        cloud.setSaveEnabled(false);
        add(cloud,8);
        line("默认只在局域网测音量和分段。开启后，电脑会把有声片段发给 DeepSeek 转写并按量计费。说“小智小智”再提问，可获得短答。",14,6);
        start = new Button(this);
        start.setTextColor(Color.WHITE);
        start.setTextSize(17);
        start.setMinHeight(dp(54));
        start.setOnClickListener(v -> {
            if (Mic.active) { stopService(new Intent(this, Mic.class)); return; }
            if (pin.length()!=6) { pin.setError("需要六位配对码"); return; }
            if (archive.isChecked() || cloud.isChecked()) {
                String storage = archive.isChecked()
                    ? "本轮最长 24 小时。电脑会加密保存有声片段，按小时归档，不自动删除。断开即停，手机不存录音。"
                    : "本轮最多 10 分钟，不保存录音。";
                String remote = cloud.isChecked()
                    ? "所有检测到的有声片段（含背景声）会发往 DeepSeek 官方 API，按量计费。"
                        + (archive.isChecked() ? "转写也会加密保存。额度用完后继续录音，停止转写和唤醒。" : "")
                    : "本轮仅局域网传输，无语音问答。";
                new AlertDialog.Builder(this).setTitle("仅在获得同意后录音")
                    .setMessage(storage + "\n\n" + remote + "\n\n确认环境合适且在场者都同意？可随时停止。")
                    .setNegativeButton("取消",null).setPositiveButton("同意并开始",(d,w)->permit()).show();
            } else permit();
        });
        add(start,16);
        line("默认短测 10 分钟，不留录音。持续记录要求电脑保持在线。通知栏可停止。",13,8);
        Button info = new Button(this);
        info.setText("手机信息与权限  ›  本机记忆");
        info.setOnClickListener(v -> startActivity(new Intent(this, Info.class)));
        add(info,14);
        line("本轮日志",19,22).setTypeface(Typeface.DEFAULT_BOLD);
        log = line("",15,10);
        log.setBackground(card("#FFFFFF"));
        log.setPadding(dp(14),dp(12),dp(14),dp(12));
    }
    private void permit() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED ||
            (Build.VERSION.SDK_INT>=33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED)) {
            requestPermissions(Build.VERSION.SDK_INT>=33 ?
                new String[]{Manifest.permission.RECORD_AUDIO,Manifest.permission.POST_NOTIFICATIONS} :
                new String[]{Manifest.permission.RECORD_AUDIO},80);
            return;
        }
        begin();
    }
    @Override public void onRequestPermissionsResult(int code, String[] names, int[] results) {
        super.onRequestPermissionsResult(code,names,results);
        if (code!=80 || results.length==0) return;
        for (int r:results) if (r!=PackageManager.PERMISSION_GRANTED) {
            Toast.makeText(this,"需要麦克风和通知权限，方便随时停止",Toast.LENGTH_LONG).show(); return;
        }
        begin();
    }
    private void begin() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        NotificationChannel channel = nm.getNotificationChannel("mic");
        if (!nm.areNotificationsEnabled() ||
            (channel != null && channel.getImportance() == NotificationManager.IMPORTANCE_NONE)) {
            Toast.makeText(this, "请到手机信息与权限页开启收音通知，方便随时停止", Toast.LENGTH_LONG).show();
            return;
        }
        Intent i=new Intent(this,Mic.class).putExtra("pin",pin.getText().toString())
            .putExtra("cloud",cloud.isChecked()).putExtra("archive",archive.isChecked());
        cloud.setChecked(false);
        archive.setChecked(false);
        try { startForegroundService(i); }
        catch (IllegalStateException | SecurityException e) {
            Toast.makeText(this, "启动失败，请在前台确认权限后重试", Toast.LENGTH_LONG).show();
        }
    }
    @Override protected void onResume(){ super.onResume(); timer.post(refresh); }
    @Override protected void onPause(){ timer.removeCallbacks(refresh); super.onPause(); }
}
