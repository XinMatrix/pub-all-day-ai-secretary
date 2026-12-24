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
    private final PhoneActions phoneActions=new PhoneActions(this);
    private VoiceLight light;
    private TextView status, greeting, hint, caption, response, listen;
    private EditText input;
    private ImageButton send;
    private LinearLayout actions;
    private Button interrupt,leave;
    private boolean connected, checking, checked;
    private long nextCheck;
    private String pendingMode, wake="马斯克", issue="", updateVersion="";
    private org.json.JSONObject shown;
    private SharedPreferences choices;

    private void spacer(float weight) {
        column.addView(new Space(this),new LinearLayout.LayoutParams(-1,0,weight));
    }

    private TextView center(String text,int size) {
        TextView t=label(column,text,size);
        t.setGravity(Gravity.CENTER);
        return t;
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        choices=getSharedPreferences("choices",MODE_PRIVATE);
        NoteStore.IO.execute(()->Reminder.restore(getApplicationContext()));
        column.setFocusableInTouchMode(true);
        status=center("正在连接",13);
        status.setMinHeight(dp(40));
        status.setOnClickListener(v -> {
            if(Mic.active) {toast("请先停止聆听");return;}
            if(!updateVersion.isEmpty()) {open(Updater.class);return;}
            new AlertDialog.Builder(this).setTitle("连接与更新")
                .setItems(new String[]{"扫码连接与更新","检查更新","重新连接"},(d,i)->{
                    if(i==0) open(LinkCamera.class);
                    else if(i==1) open(Updater.class);
                    else check();
                }).setNegativeButton("取消",null).show();
        });
        spacer(.7f);
        light=new VoiceLight(this);
        int height=getResources().getConfiguration().screenHeightDp;
        column.addView(light,-1,dp(Math.min(300,Math.max(174,height*36/100))));
        light.setOnClickListener(v -> toggle());
        light.setOnLongClickListener(v -> options());
        greeting=center("",29);
        hint=center("",14);
        caption=center("",15);
        caption.setSaveEnabled(false);
        caption.setTextColor(Color.parseColor(ACCENT));
        caption.setVisibility(View.GONE);
        caption.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        hint.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        response=center("",18);
        response.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        response.setSaveEnabled(false);
        response.setOnClickListener(v -> {
            if (Assistant.reading!=null) {phoneActions.select(Assistant.reading);return;}
            org.json.JSONObject item=Assistant.selected;
            if (item!=null && Assistant.unlocked(this) && SystemClock.elapsedRealtime()<Assistant.until) {
                startActivity(new Intent(this,Notes.class).putExtra("focus",item.optString("id")));
            } else if (Assistant.draft==null) Assistant.clear();
        });
        actions=new LinearLayout(this);
        column.addView(actions,-1,-2);
        button(actions,"放弃",v -> {
            if (!Assistant.sending && shown==Assistant.draft) Assistant.clear();
        }).setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
        LinearLayout.LayoutParams approve=new LinearLayout.LayoutParams(0,-2,2);
        approve.leftMargin=dp(8);
        button(actions,"确认存到电脑",v -> {
            if (shown!=null) Tasks.submit(getApplicationContext(),"",shown);
        }).setLayoutParams(approve);
        interrupt=button(column,"打断",v -> Mic.requestCut());
        leave=button(column,"结束对话",v -> Mic.requestLeave());
        spacer(1.3f);

        listen=center("",16);
        listen.setMinHeight(dp(58));
        listen.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        listen.setOnClickListener(v -> toggle());
        listen.setOnLongClickListener(v -> options());
        listen.setAccessibilityDelegate(new View.AccessibilityDelegate() {
            @Override public void onInitializeAccessibilityNodeInfo(View v,android.view.accessibility.AccessibilityNodeInfo info) {
                super.onInitializeAccessibilityNodeInfo(v,info);
                info.addAction(new android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction(
                    android.view.accessibility.AccessibilityNodeInfo.ACTION_LONG_CLICK,"管理权限和聆听方式"));
            }
        });
        LinearLayout bar=new LinearLayout(this);
        bar.setBackground(surface(PANEL,30));
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(18),dp(5),dp(6),dp(5));
        LinearLayout.LayoutParams barParams=new LinearLayout.LayoutParams(-1,-2);
        barParams.topMargin=dp(12);
        column.addView(bar,barParams);
        input=new EditText(this);
        input.setBackground(null);
        input.setHint("也可以打字…");
        input.setTextSize(16);
        input.setTextColor(Color.parseColor(INK));
        input.setHintTextColor(Color.parseColor(MUTED));
        input.setSingleLine();
        input.setSaveEnabled(false);
        input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        input.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            | android.view.inputmethod.EditorInfo.IME_ACTION_SEND);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(500)});
        input.setOnEditorActionListener((v,id,e) -> {
            if (id==android.view.inputmethod.EditorInfo.IME_ACTION_SEND ||
                (e!=null && e.getKeyCode()==KeyEvent.KEYCODE_ENTER && e.getAction()==KeyEvent.ACTION_DOWN)) {
                submit(); return true;
            }
            return false;
        });
        bar.addView(input,new LinearLayout.LayoutParams(0,dp(48),1));
        send=new ImageButton(this);
        send.setBackground(surface(SOFT,26));
        send.setImageDrawable(icon("send",ACCENT));
        send.setOnClickListener(v -> submit());
        send.setOnLongClickListener(v -> phoneActions.local(input.getText().toString()));
        send.setContentDescription("发送，长按仅在手机查找");
        bar.addView(send,dp(48),dp(48));
    }

    void consumeLocalQuery() {
        input.setText("");
        column.requestFocus();
        getSystemService(android.view.inputmethod.InputMethodManager.class)
            .hideSoftInputFromWindow(input.getWindowToken(),0);
    }

    private boolean options() {
        new AlertDialog.Builder(this).setTitle("聆听与权限")
            .setItems(new String[]{"管理权限","这次也帮我记下日常对话","语音对话，不保存录音","只测声音","仅在电脑保存录音","扫码连接与更新","改回家庭网络","仅在手机查找","今天与提醒","检查更新"},
                (d,i) -> {
                    if (i==8) {open(Today.class);return;}
                    if (i==7) {phoneActions.local(input.getText().toString());return;}
                    if (i==0) { open(Info.class); return; }
                    if (Mic.active) { toast("请先停止聆听"); return; }
                    if (i==5) {open(LinkCamera.class);return;}
                    if (i==9) {open(Updater.class);return;}
                    if (i==6) {
                        getSharedPreferences("network",0).edit().remove("relay").apply();
                        connected=false;
                        check();
                        return;
                    }
                    if (!ready()) return;
                    String mode=new String[]{"","assist-auto/1","cloud-barge-chat","local","record"}[i];
                    String message=i<=2 ? audioNotice()+(i==1 ?
                        "\n额外按量计费。没叫我时也会分析对话，可能把旁人的话记在手机里。" : "\n这次不保存录音，最多 10 分钟。")
                        : "请先征得在场的人同意。声音只传到电脑，"+(i==3?"不保存，最多 10 分钟。":"加密保存，断网时手机暂存后补传，最长 24 小时。");
                    new AlertDialog.Builder(this).setMessage(message).setNegativeButton("取消",null)
                        .setPositiveButton("同意并开始",(x,w) -> permit(mode)).show();
                }).setNegativeButton("关闭",null).show();
        return true;
    }

    private String audioNotice() {
        return "请先征得在场的人同意。开启后，即使没叫我，含背景声的有声片段也会交给 DeepSeek 处理，按用量计费。追问会带上最近 6 轮对话。手机解锁时可能读出私密内容。安静时只发状态，开口时会带上前一小段声音。";
    }

    private void toggle() {
        if (Mic.active) { stopService(new Intent(this,Mic.class)); return; }
        if (!ready()) return;
        Assistant.clear();
        if (choices.getBoolean("voice13",false)) { permit("assist/1"); return; }
        new AlertDialog.Builder(this).setTitle("开始聆听？")
            .setMessage(audioNotice()+"电脑开启保存时，会加密保存录音和文字。断网时手机加密暂存，重连只补存录音。长按聆听按钮可以更改权限。")
            .setNeutralButton("权限",(d,w) -> open(Info.class)).setNegativeButton("取消",null)
            .setPositiveButton("同意并开始",(d,w) -> {
                choices.edit().putBoolean("voice13",true).apply();
                permit("assist/1");
            }).show();
    }

    private void submit() {
        String text=input.getText().toString().trim();
        if (text.isEmpty() || Assistant.sending || !ready()) return;
        Mic.clearVoice();
        if (Assistant.draft!=null) { toast("先确认或放弃这份草稿"); return; }
        if (choices.getBoolean("text",false)) { transmit(text); return; }
        new AlertDialog.Builder(this).setTitle("发送消息？")
            .setMessage("你输入的文字会通过电脑交给 DeepSeek 处理，按用量计费。查到的内容只在手机上显示。")
            .setNegativeButton("取消",null).setPositiveButton("同意并发送",(d,w) -> {
                choices.edit().putBoolean("text",true).apply();
                transmit(text);
            }).show();
    }

    private void transmit(String text) {
        input.setText("");
        column.requestFocus();
        getSystemService(android.view.inputmethod.InputMethodManager.class)
            .hideSoftInputFromWindow(input.getWindowToken(),0);
        Tasks.submit(getApplicationContext(),text,null);
    }

    private void toast(String text) { Toast.makeText(this,text,Toast.LENGTH_SHORT).show(); }

    private boolean ready() {
        if (Mic.reconnecting) { toast("正在重新连接电脑"); return false; }
        if (connected || Mic.capturing) return true;
        check();
        toast(issue.isEmpty()?"正在连接电脑":issue);
        return false;
    }

    private void check() {
        if (checking) return;
        checking=true;
        Preflight.run(this,!checked,r -> {
            checked=r.connected;
            checking=false;
            connected=r.connected;
            updateVersion=r.update;
            if (connected) Today.connected(this);
            issue=r.connected?"":r.summary;
            wake=r.wake;
            nextCheck=SystemClock.elapsedRealtime()+(connected?60000:12000);
        });
    }

    private void update(TextView view,String value) {
        if (!TextUtils.equals(view.getText(),value)) view.setText(value);
    }

    private final Runnable refresh=new Runnable() {
        boolean initialized, wasActive;
        public void run() {
            long now=SystemClock.elapsedRealtime();
            boolean active=Mic.active, online=!Mic.reconnecting && (connected || Mic.capturing);
            if (!active && now>=nextCheck) check();
            if (!Assistant.unlocked(Main.this) || (Assistant.draft!=null ?
                now>=Assistant.expiry : !Assistant.last.isEmpty() && now>=Assistant.until)) Assistant.clear();
            phoneActions.expire();
            shown=Assistant.draft;
            String answer=Assistant.sending?"正在处理…":Assistant.last;
            if (shown!=null) answer+="\n"+shown.optString("body");
            boolean empty=answer.isEmpty();
            if(!Assistant.unlocked(Main.this)) Mic.clearVoice();
            String stage=active && now<Mic.progressUntil ? Mic.progress : "";
            boolean error=!stage.isEmpty() && Mic.problem;
            String words=active && now<Mic.captionUntil ? Mic.caption : "";
            update(caption,words.isEmpty()?"":"你说  "+words);
            caption.setVisibility(words.isEmpty()?View.GONE:View.VISIBLE);
            String link=active?"●  已连接":updateVersion.isEmpty()?"●  已连接   ·   扫码":"●  可更新至 "+updateVersion;
            update(status,Mic.reconnecting?"正在重连":online?link:issue.isEmpty()?"正在连接":"电脑未连接   ·   扫码");
            status.setTextColor(Color.parseColor(online?"#89DBC3":MUTED));
            light.listening(Mic.capturing);
            int hour=java.util.Calendar.getInstance().get(java.util.Calendar.HOUR_OF_DAY);
            String hello=hour<6?"夜深了":hour<12?"早上好":hour<18?"下午好":"晚上好";
            update(greeting,!active?hello:!Mic.capturing?"正在连接":error?"这次没能回答":
                !stage.isEmpty()?stage:Mic.speaking?"正在回答":
                Mic.thinking?"让我想想":Mic.inChat?"我在听":"聆听中");
            update(hint,Mic.reconnecting?(Mic.recordMode?"语音正加密暂存在手机":"断网期间不保存声音"):!online && !issue.isEmpty() ? ("电脑未连接".equals(issue)?getSharedPreferences("network",0).contains("relay")?"请检查网络和电脑上的连接服务":"请打开电脑端，或长按聆听按钮扫码":issue)
                : error?stage:!stage.isEmpty()?(empty?"聆听中":stage)
                : !active?"今天想聊些什么？":!Mic.cloudMode?"声音正在传到电脑":Mic.inChat?"可以直接说话":"说「"+wake+"」叫我");
            greeting.setVisibility(empty?View.VISIBLE:View.GONE);
            hint.setTextColor(Color.parseColor(error?"#FFB9C8":MUTED));
            hint.setVisibility(empty||active?View.VISIBLE:View.GONE);
            if (!TextUtils.equals(response.getText(),answer)) {
                response.setText(answer);
                if (!empty) scroll.post(() -> scroll.smoothScrollTo(0,Math.max(0,(words.isEmpty()?response:caption).getTop()-dp(78))));
                else scroll.scrollTo(0,0);
            }
            response.setVisibility(empty?View.GONE:View.VISIBLE);
            actions.setVisibility(shown==null?View.GONE:View.VISIBLE);
            interrupt.setVisibility(active && Mic.speaking && Mic.bargeMode?View.VISIBLE:View.GONE);
            leave.setVisibility(active && Mic.cloudMode && (Mic.inChat || Mic.speaking || Mic.thinking)?View.VISIBLE:View.GONE);
            if (!initialized || wasActive!=active) {
                initialized=true;
                wasActive=active;
                String ink=active?"#FFB9C8":DARK;
                listen.setTextColor(Color.parseColor(ink));
                listen.setBackground(surface(active?"#40232F":ACCENT,32));
                android.text.SpannableString title=new android.text.SpannableString(active?"   停止聆听":"   开始聆听");
                android.graphics.drawable.Drawable glyph=icon(active?"stop":"mic",ink);
                glyph.setBounds(0,0,dp(21),dp(21));
                title.setSpan(new android.text.style.ImageSpan(glyph),0,1,Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                listen.setText(title);
            }
            Assistant.UI.postDelayed(this,350);
        }
    };

    @Override protected void onResume() {
        super.onResume();
        Assistant.visible=true;
        nextCheck=0;
        refresh.run();
    }

    @Override protected void onPause() {
        Assistant.UI.removeCallbacks(refresh);
        phoneActions.dismiss();
        Assistant.visible=false;
        Assistant.clear();
        Mic.clearVoice();
        caption.setText("");
        hint.setText("");
        response.setText("");
        shown=null;
        actions.setVisibility(View.GONE);
        super.onPause();
    }

    private void permit(String mode) {
        if (Mic.active) return;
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
            Toast.makeText(this, "长按麦克风，打开权限设置，允许通知", Toast.LENGTH_LONG).show();
            return;
        }
        if (pendingMode==null || Mic.active) return;
        Intent i=new Intent(this,Mic.class)
            .putExtra("mode",pendingMode);
        pendingMode=null;
        try { startForegroundService(i); }
        catch (IllegalStateException | SecurityException e) {
            Toast.makeText(this, "启动失败，请在前台确认权限后重试", Toast.LENGTH_LONG).show();
        }
    }
}
