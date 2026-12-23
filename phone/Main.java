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
    private Button start, interrupt, leave, other;
    private TextView policy, codeLabel, session;
    private EditText pin;
    private String pendingMode;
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
            interrupt.setVisibility(active && Mic.speaking && Mic.bargeMode ? View.VISIBLE : View.GONE);
            leave.setVisibility(active && Mic.cloudMode && (Mic.inChat || Mic.speaking || Mic.thinking)
                ? View.VISIBLE : View.GONE);
            session.setVisibility(active && Mic.cloudMode ? View.VISIBLE : View.GONE);
            update(session, Mic.conversation);
            if (recording == null || recording != active) {
                recording = active;
                for (View view : new View[]{codeLabel,pin,policy,other})
                    view.setVisibility(active ? View.GONE : View.VISIBLE);
                start.setText(active ? "停止收音" : "同意并开始");
                start.setBackground(card(active ? "#A2372B" : "#12614E"));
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
        line("XinMatrix   /   80 号秘书     0.6.1",14,6);
        state = line("等待连接",27,8);
        state.setTypeface(Typeface.DEFAULT_BOLD);
        meter = line("等待电脑回执",15,10);
        meter.setBackground(card("#D8EDDF"));
        meter.setPadding(dp(16),dp(14),dp(16),dp(14));
        session = line("",17,12);
        session.setBackground(card("#FFF1CD"));
        session.setPadding(dp(14),dp(12),dp(14),dp(12));
        session.setVisibility(View.GONE);
        codeLabel = line("电脑上的六位配对码",14,18);
        pin = new EditText(this);
        pin.setHint("输入配对码");
        pin.setSaveEnabled(false);
        pin.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_VARIATION_PASSWORD);
        pin.setFilters(new InputFilter[]{new InputFilter.LengthFilter(6)});
        add(pin,4);
        policy = line("先说电脑面板上的唤醒词，听完两声提示音再提问。播报时可插话，答完 15 秒内可追问。自然告别即可结束对话。\n\n开始前请确认在场者同意。电脑开启归档时会加密保存录音和转写，最长 24 小时，否则短测 10 分钟。所有有声片段含背景声都会发送到 DeepSeek，追问附最近 6 轮问答，按量计费。",14,10);
        start = new Button(this);
        start.setTextColor(Color.WHITE);
        start.setTextSize(17);
        start.setMinHeight(dp(54));
        start.setOnClickListener(v -> {
            if (Mic.active) stopService(new Intent(this, Mic.class));
            else permit("auto-cloud-barge-chat");
        });
        add(start,14);
        other = new Button(this);
        other.setText("其他方式 · 不保存或仅局域网");
        other.setOnClickListener(v -> new AlertDialog.Builder(this)
            .setTitle("确认在场者同意后，点选即开始")
            .setItems(new String[]{"云端对话 · 按量计费，不保存，10 分钟","局域网测音 · 不保存，10 分钟","仅电脑加密记录 · 不上云，最长 24 小时"},
                (d,w) -> permit(new String[]{"cloud-barge-chat","local","record"}[w]))
            .setNegativeButton("取消",null).show());
        add(other,6);
        interrupt = new Button(this);
        interrupt.setText("打断播报，继续说");
        interrupt.setVisibility(View.GONE);
        interrupt.setOnClickListener(v -> Mic.requestCut());
        add(interrupt,4);
        leave = new Button(this);
        leave.setText("结束对话，继续收音");
        leave.setVisibility(View.GONE);
        leave.setOnClickListener(v -> Mic.requestLeave());
        add(leave,4);
        Button info = new Button(this);
        info.setText("手机信息与权限  ›  本机记忆");
        info.setOnClickListener(v -> startActivity(new Intent(this, Info.class)));
        add(info,14);
        line("本轮日志",19,22).setTypeface(Typeface.DEFAULT_BOLD);
        log = line("",15,10);
        log.setBackground(card("#FFFFFF"));
        log.setPadding(dp(14),dp(12),dp(14),dp(12));
    }
    private void permit(String mode) {
        if (Mic.active) return;
        if (pin.length()!=6) { pin.setError("需要六位配对码"); return; }
        pendingMode=mode;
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
        if (pendingMode==null || Mic.active || pin.length()!=6) return;
        Intent i=new Intent(this,Mic.class).putExtra("pin",pin.getText().toString())
            .putExtra("mode",pendingMode);
        pendingMode=null;
        try { startForegroundService(i); }
        catch (IllegalStateException | SecurityException e) {
            Toast.makeText(this, "启动失败，请在前台确认权限后重试", Toast.LENGTH_LONG).show();
        }
    }
    @Override protected void onResume(){ super.onResume(); timer.post(refresh); }
    @Override protected void onPause(){ timer.removeCallbacks(refresh); super.onPause(); }
}
