package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.*;
import android.text.*;
import android.view.*;
import android.widget.*;

public class Main extends LocalPage {
    private TextView state, meter, log;
    private Button start, interrupt, leave, other;
    private TextView session, route;
    private LinearLayout setup;
    private EditText pin;
    private CheckBox auto;
    private Button desk;
    private String pendingMode;
    private Boolean recording;
    private boolean checked, checkFailed;
    private static void update(TextView view, String text) {
        if (!TextUtils.equals(view.getText(), text)) view.setText(text);
    }
    private final Handler timer = new Handler(Looper.getMainLooper());
    private final Runnable refresh = new Runnable() {
        public void run() {
            update(state, Mic.active ? Mic.state : checkFailed ? "自检未完成" : checked ? "准备就绪" : "启动自检中");
            update(route, Mic.capturing ? "麦克风开启   /   " + (Mic.cloudMode?"云端转写":"不上云")
                + (Mic.recordMode?"   /   电脑归档":"   /   不归档")
                : Mic.active ? "连接中   /   等待开麦" : "麦克风关闭 · 未收音 · 未归档");
            update(meter, Mic.metrics);
            update(log, Mic.history());
            boolean active = Mic.active;
            update(desk,Assistant.draft!=null && SystemClock.elapsedRealtime()<Assistant.expiry ?
                "任务中心  ·  草稿待确认   ›" : "任务中心  ·  文字委托与提醒   ›");
            interrupt.setVisibility(active && Mic.speaking && Mic.bargeMode ? View.VISIBLE : View.GONE);
            leave.setVisibility(active && Mic.cloudMode && (Mic.inChat || Mic.speaking || Mic.thinking)
                ? View.VISIBLE : View.GONE);
            session.setVisibility(active && Mic.cloudMode ? View.VISIBLE : View.GONE);
            update(session, Mic.conversation);
            if (recording == null || recording != active) {
                recording = active;
                for (View view : new View[]{setup,other})
                    view.setVisibility(active ? View.GONE : View.VISIBLE);
                start.setText(active ? "停止收音" : "同意并开始");
                tint(start, active ? "#A2372B" : GREEN, "#FFFFFF");
            }
            timer.postDelayed(this, 450);
        }
    };
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        boolean large = getResources().getConfiguration().fontScale > 1.2f;
        label(column, large ? "80 号秘书    /    0.8" : "XINMATRIX    /    80 号秘书    ·    0.8",14);
        LinearLayout hero = card("","");
        hero.setBackground(surface("#103E35",20));
        state = label(hero,"正在启动",26);
        state.setTextColor(Color.WHITE);
        route = label(hero,"",14);
        route.setTextColor(Color.parseColor("#CDF0D9"));
        session = label(hero,"",17);
        session.setTextColor(Color.parseColor("#FFE3A4"));
        Button checks = button(hero,"正在自检  ·  16 项",v -> open(Health.class));
        tint(checks,"#245547","#FFFFFF");
        Preflight.run(this,null,r -> {
            checked=true;
            checkFailed=!r.completed;
            checks.setText("自检  /  "+r.summary+"   ›");
        });
        LinearLayout nav = new LinearLayout(this);
        nav.setPadding(0,dp(6),0,0);
        column.addView(nav,-1,-2);
        Class<?>[] targets={Notes.class,Info.class,Sync.class};
        String[] names={"个人记忆","信息权限","同步记录"};
        for (int i=0;i<3;i++) {
            Class<?> target=targets[i];
            Button entry=button(nav,names[i],v -> open(target));
            entry.setContentDescription(i==1?"手机信息与权限":names[i]);
            tint(entry,"#FFFFFF",INK);
            entry.setMinHeight(dp(60));
            entry.setPadding(dp(2),dp(8),dp(2),dp(8));
            if (large) entry.setTextSize(14);
            if (getResources().getConfiguration().fontScale > 1.65f ||
                getResources().getConfiguration().screenWidthDp < 350)
                entry.setText(names[i].substring(0,2)+"\n"+names[i].substring(2));
            LinearLayout.LayoutParams params=new LinearLayout.LayoutParams(0,LinearLayout.LayoutParams.WRAP_CONTENT,1);
            if (i>0) params.leftMargin=dp(6);
            entry.setLayoutParams(params);
        }
        desk=button(column,"任务中心  ·  文字委托与提醒   ›",v -> open(Tasks.class));
        tint(desk,"#D7EAE2",INK);
        setup = card("语音对话","说「马斯克」，双响后提问。可插话和追问。");
        pin = pinField(setup);
        label(setup,"请确认在场者同意。所有有声段含背景声送 DeepSeek，追问带最近 6 轮，按量计费。电脑开启归档时加密保存录音和转写。",14);
        label(setup,"解锁时可能读出私人记忆。电脑草稿需单独确认。",14);
        auto=new CheckBox(this);
        auto.setText("本轮未唤醒时也筛选长期记忆");
        auto.setSaveEnabled(false);
        setup.addView(auto,-1,-2);
        TextView extra=label(setup,"额外计费。日常转写会送模型筛选，可能把旁人原话存入本机。请先取得同意。",14);
        extra.setVisibility(View.GONE);
        auto.setOnCheckedChangeListener((b,on) -> extra.setVisibility(on?View.VISIBLE:View.GONE));
        start = button(column,"同意并开始",v -> {
            if (Mic.active) stopService(new Intent(this, Mic.class));
            else permit(auto.isChecked()?"assist-auto/1":"assist/1");
        });
        other = button(column,"其他方式 · 不保存或仅局域网",v -> new AlertDialog.Builder(this)
            .setTitle("确认在场者同意后，点选即开始")
            .setItems(new String[]{"云端对话 · 按量计费，不保存，10 分钟","局域网测音 · 不保存，10 分钟","仅电脑加密记录 · 不上云，最长 24 小时"},
                (d,w) -> permit(new String[]{"cloud-barge-chat","local","record"}[w]))
            .setNegativeButton("取消",null).show());
        interrupt = button(column,"打断播报，继续说",v -> Mic.requestCut());
        leave = button(column,"结束对话，继续收音",v -> Mic.requestLeave());
        LinearLayout recent = card("本轮语音","仅保留最近 35 条，开始下一轮后清空");
        meter = label(recent,"",15);
        log = label(recent,"",15);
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
            Toast.makeText(this, "请到信息权限页开启收音通知，方便随时停止", Toast.LENGTH_LONG).show();
            return;
        }
        if (pendingMode==null || Mic.active || pin.length()!=6) return;
        Intent i=new Intent(this,Mic.class).putExtra("pin",pin.getText().toString())
            .putExtra("mode",pendingMode);
        auto.setChecked(false);
        pendingMode=null;
        pin.setText("");
        try { startForegroundService(i); }
        catch (IllegalStateException | SecurityException e) {
            Toast.makeText(this, "启动失败，请在前台确认权限后重试", Toast.LENGTH_LONG).show();
        }
    }
    @Override protected void onResume(){ super.onResume(); timer.post(refresh); }
    @Override protected void onPause(){ timer.removeCallbacks(refresh); super.onPause(); }
}
