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
    private TextView status,response,listen,wakeButton;
    private boolean headsetSelected,pendingHeadset;
    private WakeEdge edge;
    private ListView history;
    private SettingsMenu settings;
    private int savedFirst=-1, savedTop, savedPages;
    private final Lines lines=new Lines();
    private long displayed=-1, screen;
    private boolean loading;
    private LinearLayout actions;
    private boolean connected, checking, checked;
    private long nextCheck;
    private String pendingMode, wake="马斯克", issue="", updateVersion="", route="";
    private org.json.JSONObject shown;
    private SharedPreferences choices;

    private final class Lines extends BaseAdapter {
        org.json.JSONArray data=new org.json.JSONArray();
        public int getCount() {return data.length();}
        public Object getItem(int i) {return data.opt(i);}
        public long getItemId(int i) {return i;}
        public View getView(int i,View view,ViewGroup parent) {
            FrameLayout row=(FrameLayout)view;
            if(row==null) {
                row=new FrameLayout(Main.this);
                row.setPadding(0,dp(6),0,dp(6));
                TextView text=new TextView(Main.this);
                text.setTextSize(17);
                text.setSaveEnabled(false);
                text.setLineSpacing(dp(4),1);
                text.setTextColor(Color.parseColor(INK));
                row.addView(text);
            }
            TextView text=(TextView)row.getChildAt(0);
            org.json.JSONObject entry=data.optJSONObject(i);
            boolean answer=entry.optBoolean("answer");
            FrameLayout.LayoutParams style=new FrameLayout.LayoutParams(-2,-2,
                answer?Gravity.START:Gravity.END);
            style.setMarginStart(answer?0:dp(34));
            style.setMarginEnd(answer?dp(18):0);
            text.setLayoutParams(style);
            text.setBackground(answer?null:surface("#29283A",19));
            text.setPadding(dp(answer?3:16),dp(11),dp(answer?3:16),dp(11));
            boolean details=entry.has("sources") || entry.has("detail");
            String stamp=entry.has("at")?new java.text.SimpleDateFormat("MM-dd HH:mm",java.util.Locale.CHINA)
                .format(new java.util.Date(entry.optLong("at"))):"";
            String body=entry.optString("text");
            String footer=stamp+(details?(entry.has("sources")?"    查看详情与出处  ›":"    展开全文  ›"):"");
            SpannableString msg=new SpannableString(footer.isEmpty()?body:body+"\n"+footer);
            if(!footer.isEmpty()){
                msg.setSpan(new android.text.style.RelativeSizeSpan(0.72f),body.length()+1,msg.length(),Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                msg.setSpan(new android.text.style.ForegroundColorSpan(Color.parseColor(details?ACCENT:MUTED)),
                    body.length()+1,msg.length(),Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            }
            text.setText(msg);
            return row;
        }
    }

    void present(long requested,long version,org.json.JSONArray items) {
        if(requested!=screen) return;
        loading=false;
        if(version!=SpeechLog.revision || !Assistant.visible || !Assistant.unlocked(this)) return;
        boolean follow=lines.getCount()==0 || history.getLastVisiblePosition()>=lines.getCount()-1;
        int previous=lines.getCount(),first=history.getFirstVisiblePosition();
        int top=history.getChildCount()==0?0:history.getChildAt(0).getTop()-history.getPaddingTop();
        displayed=version;
        lines.data=items;
        lines.notifyDataSetChanged();
        if(savedFirst>=0 && savedFirst<items.length())
            history.setSelectionFromTop(savedFirst,savedTop);
        else if(follow && items.length()>0) history.setSelection(items.length()-1);
        else if(items.length()-previous>=SpeechLog.LIMIT/2)
            history.setSelectionFromTop(first+items.length()-previous,top);
        savedFirst=-1;
        renderHistory(true,Mic.active);
    }

    private void renderHistory(boolean unlocked,boolean active) {
        // A pending encrypted read is not an empty conversation.
        boolean empty=unlocked && displayed==SpeechLog.revision && lines.getCount()==0 && response.length()==0;
        light.setVisibility(empty?View.VISIBLE:View.GONE);
        light.listening(active && empty);
        history.setVisibility(unlocked && lines.getCount()>0?View.VISIBLE:View.GONE);
    }

    private void hideConversation() {
        screen++;
        loading=false;
        displayed=-1;
        lines.data=new org.json.JSONArray();
        lines.notifyDataSetChanged();
        response.setText("");
        response.setVisibility(View.GONE);
        actions.setVisibility(View.GONE);
        renderHistory(false,false);
        edge.awake(false);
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
        scroll.removeView(column);
        FrameLayout root=new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor(BG));
        edge=new WakeEdge(this);
        root.addView(edge,-1,-1);
        root.addView(column,-1,-1);
        setContentView(root);
        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(Color.TRANSPARENT);
        if(Build.VERSION.SDK_INT>=30) getWindow().setDecorFitsSystemWindows(false);
        else getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
            |View.SYSTEM_UI_FLAG_LAYOUT_STABLE|View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        column.setOnApplyWindowInsetsListener((v,insets)->{
            column.setPadding(dp(22),dp(5)+insets.getSystemWindowInsetTop(),dp(22),dp(20)+insets.getSystemWindowInsetBottom());
            return insets;
        });
        column.requestApplyInsets();
        LinearLayout toolbar=new LinearLayout(this);
        toolbar.setGravity(Gravity.CENTER_VERTICAL|Gravity.END);
        column.addView(toolbar,-1,-2);
        status=label(toolbar,"",14);
        status.setLayoutParams(new LinearLayout.LayoutParams(-2,-2));
        status.setPadding(dp(12),0,dp(10),0);
        status.setMinHeight(dp(48));
        status.setGravity(Gravity.CENTER_VERTICAL);
        status.setOnClickListener(v->{
            if(!Mic.active && !updateVersion.isEmpty()) open(Updater.class);
            else options();
        });
        ImageButton gear=new ImageButton(this);
        gear.setContentDescription("设置");
        gear.setImageDrawable(icon("gear",INK));
        gear.setBackground(new android.graphics.drawable.RippleDrawable(
            android.content.res.ColorStateList.valueOf(0x27ffffff),null,surface("#FFFFFF",24)));
        gear.setOnClickListener(v->options());
        toolbar.addView(gear,dp(48),dp(48));
        FrameLayout content=new FrameLayout(this);
        column.addView(content,new LinearLayout.LayoutParams(-1,0,1));
        light=new VoiceLight(this);
        light.setVisibility(View.GONE);
        content.addView(light,new FrameLayout.LayoutParams(-1,dp(270),Gravity.CENTER));
        history=new ListView(this);
        history.setAdapter(lines);
        history.setOnItemClickListener((p,v,i,id)->{
            org.json.JSONObject row=lines.data.optJSONObject(i);
            if(row==null || !Assistant.visible || !Assistant.unlocked(this))return;
            if(row.has("detail") || row.has("sources")){
                String full=row.optString("detail",row.optString("text"));
                String sources=row.optString("sources");
                showSources(full+(sources.isEmpty()?"":"\n\n出处\n"+sources));
            }
        });
        history.setOnScrollListener(new AbsListView.OnScrollListener(){
            boolean browsing;
            public void onScrollStateChanged(AbsListView v,int state){
                browsing=state!=SCROLL_STATE_IDLE;
                if(browsing)onScroll(v,history.getFirstVisiblePosition(),0,lines.getCount());
            }
            public void onScroll(AbsListView v,int first,int count,int total){
                if(browsing && first<=1 && total>0 && !loading && displayed==SpeechLog.revision
                        && SpeechLog.olderPages>0 && Assistant.visible && Assistant.unlocked(Main.this)){
                    SpeechLog.requested++;
                    SpeechLog.revision++;
                }
            }
        });
        history.setDivider(null);
        history.setSelector(new android.graphics.drawable.ColorDrawable(Color.TRANSPARENT));
        history.setVerticalScrollBarEnabled(false);
        history.setStackFromBottom(true);
        history.setTranscriptMode(AbsListView.TRANSCRIPT_MODE_NORMAL);
        history.setPadding(0,dp(8),0,dp(22));
        history.setSaveEnabled(false);
        content.addView(history,-1,-1);
        response=center("",18);
        response.setMaxHeight(getResources().getDisplayMetrics().heightPixels/3);
        response.setMovementMethod(new android.text.method.ScrollingMovementMethod());
        response.setGravity(Gravity.START);
        response.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        response.setSaveEnabled(false);
        response.setOnClickListener(v -> {
            if(!Assistant.sources.isEmpty() && Assistant.unlocked(this) && SystemClock.elapsedRealtime()<Assistant.until){
                showSources(Assistant.sources);
                return;
            }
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
        wakeButton=center("按键唤醒",16);
        wakeButton.setMinHeight(dp(48));
        wakeButton.setTextColor(Color.parseColor(ACCENT));
        wakeButton.setVisibility(View.GONE);
        wakeButton.setOnClickListener(v->Mic.wakeFromKey());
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
    }

    private AlertDialog privateDialog;

    private void showSources(String sources) {
        TextView text=new TextView(this);
        text.setText(sources);
        text.setTextIsSelectable(true);
        text.setTextSize(15);
        text.setPadding(dp(22),dp(12),dp(22),dp(16));
        ScrollView page=new ScrollView(this);
        page.addView(text);
        privateDialog=prompt("note","回答详情").setView(page)
            .setPositiveButton("关闭",null).create();
        privateDialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        privateDialog.show();
    }

    private void ask() {
        if(!Assistant.unlocked(this)) return;
        if(Assistant.sending || Assistant.draft!=null){toast("请先处理当前任务");return;}
        EditText input=new EditText(this);
        input.setHint("查记忆、搜新闻或粘贴公开网址");
        input.setMaxLines(5);
        input.setSaveEnabled(false);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(480)});
        inputStyle(input);
        privateDialog=prompt("search","搜索与记忆")
            .setMessage("查记忆仅在本地检索。联网查会将搜索词或公开链接发给 DeepSeek，按量计费。勿输入密钥或隐私。问答和出处在手机加密保存。")
            .setView(inset(input)).setNegativeButton("取消",null)
            .setNeutralButton("查记忆",null)
            .setPositiveButton("联网查",null).create();
        privateDialog.show();
        // Do not let the framework dismiss an unfinished question on failure.
        privateDialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(v->askFor(input,false));
        privateDialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->askFor(input,true));
    }

    private void askFor(EditText input,boolean web) {
        String value=input.getText().toString().trim();
        if(value.isEmpty()){toast("请先输入问题");return;}
        if(!ready() || !Assistant.unlocked(this)) return;
        if(Assistant.sending || Assistant.draft!=null){toast("请先处理当前任务");return;}
        privateDialog.dismiss();
        closeSettings();
        Tasks.ask(getApplicationContext(),(web?"联网查 ":"查记忆 ")+value);
    }

    private boolean options() {
        if(settings!=null && settings.showing()) return true;
        settings=new SettingsMenu(this);
        fillSettings(settings);
        settings.show();
        return true;
    }

    void settingsClosed(SettingsMenu menu) {
        if(settings==menu) settings=null;
    }

    private void closeSettings() {
        if(settings!=null) settings.dismiss();
    }

    private void fillSettings(SettingsMenu menu) {
        boolean live=Mic.active;
        String network=route.isEmpty()?"":route+" · ";
        String connection=network+(Mic.reconnecting?"重连中":
            (connected || Mic.capturing)?"已连接":checking?"连接中":"未连接");
        if(!menu.needsRows(connection,live+"/"+headsetSelected+"/"+dailyEnabled()+"/"+updateVersion)) return;
        if(live) {
            menu.section("正在聆听");
            menu.row("pause","打断播报","",Mic::requestCut);
            menu.row("stop","结束这轮对话","继续聆听，等待下次唤醒",Mic::requestLeave);
        }
        menu.section("常用");
        menu.row("search","搜索与记忆","",this::ask);
        menu.row("calendar","今天与提醒","",()->open(Today.class));
        menu.row("shield","管理权限","",()->open(Info.class));
        if(!live) {
            menu.section("电脑连接");
            menu.row("link","重新连接","断线时重试，不改地址",()->{
                if(checking) toast("正在连接电脑");
                else {connected=false;check();}
            });
            menu.row("scan","扫码配对电脑","首次使用或更换电脑时扫码",()->open(LinkCamera.class));
            menu.row("retry","恢复默认连接","移除扫码保存的中转地址",this::restoreConnection);
            String version="";
            try {version=getPackageManager().getPackageInfo(getPackageName(),0).versionName;}
            catch(PackageManager.NameNotFoundException ignored) {}
            menu.section("应用更新");
            menu.row("download","检查更新",updateVersion.isEmpty()?"当前版本 "+version:"可更新至 "+updateVersion,
                ()->open(Updater.class));
            menu.section("耳麦与日记");
            menu.row("wave","耳麦中继",headsetSelected?"已选蓝牙耳麦板":"当前使用手机",
                ()->startActivityForResult(new Intent(this,Headset.class),81));
            menu.row("note","后台 AI 整理",dailyEnabled()?"已开启 · 按量计费":"仅本地索引",()->consent(false));
            menu.section("本次聆听方式");
            for(int i=0;i<MODE_NAMES.length;i++) {
                final int index=i;
                menu.row(MODE_ICONS[i],MODE_NAMES[i],"",()->modePrompt(index));
            }
        }
        menu.section("本机数据");
        menu.row("trash","清除手机对话记录","",this::clearHistory);
    }

    private static final String[] MODE_NAMES={"筛选日常记忆","临时语音对话","只测声音","仅在电脑保存录音"};
    private static final String[] MODE_ICONS={"note","clock","wave","record"};

    private void restoreConnection() {
        prompt("retry","恢复默认连接？")
            .setMessage("移除扫码保存的中转地址，改用应用自带的连接方式。电脑配对和聊天记录都会保留。")
            .setNegativeButton("取消",null).setPositiveButton("恢复",(x,w)->{
                Peer.restoreDefault(this);
                toast("已恢复默认连接");
                connected=checked=false;
                updateVersion=route=issue="";
                check();
            }).show();
    }

    private void modePrompt(int i) {
        String mode=new String[]{dailyEnabled()?"assist-both/3":"assist-auto/3","cloud-barge-chat","local","record"}[i];
        String message=i<=1 ? audioNotice()+(i==0 ?
            "本次还会筛选长期记忆，可能记下旁人的话，额外计费。电脑归档时生成加密日记。"+
            (dailyEnabled()?"后台 AI 整理已开启，日常转写会另发给 DeepSeek 提取主题，单独计费。":"日记仅用本地索引。") :
            "本轮不保存录音，文字仅在前台临时显示，最多 10 分钟。")
            : "请先征得在场的人同意。声音只传到电脑，"+(i==2?"不保存，最多 10 分钟。":"加密保存，断网时手机暂存后补传，最长 24 小时。");
        prompt(MODE_ICONS[i],MODE_NAMES[i]).setMessage(message).setNegativeButton("取消",null)
            .setPositiveButton("同意并开始",(x,w)->{if(ready() && Assistant.unlocked(this))permit(mode);}).show();
    }

    private void clearHistory() {
        prompt("trash","清除手机对话记录？")
            .setMessage("电脑上的加密记录和单独保存的记忆会保留。")
            .setNegativeButton("取消",null).setPositiveButton("清除",(d,w)->{savedFirst=-1;SpeechLog.clear(this);}).show();
    }

    private String audioNotice() {
        return "请先征得在场的人同意。开启后，即使没叫我，含背景声的有声片段也会交给 DeepSeek 处理，按用量计费。询问实时信息或要求联网时，公开搜索词或链接会交给 DeepSeek 搜索，另行计费。可在齿轮里选择仅查记忆。追问会带上最近 6 轮对话。手机解锁时可能读出私密内容。安静时只发状态，开口时会带上前一小段声音。";
    }

    @Override protected void onActivityResult(int request,int result,Intent data){
        super.onActivityResult(request,result,data);
        if(request==81 && result==RESULT_OK && data!=null && !Mic.active){
            headsetSelected=data.getBooleanExtra("headset",false);
            toast(headsetSelected?"已选择耳麦板，点击开始聆听后才会开麦":"已切换回手机");
        }
    }
    @Override public boolean onKeyDown(int code,KeyEvent event){
        if(Mic.usingHeadset && Mic.capturing && (code==KeyEvent.KEYCODE_HEADSETHOOK ||
                code==KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE)){
            if(event.getRepeatCount()==0)Mic.wakeFromKey();
            return true;
        }
        return super.onKeyDown(code,event);
    }

    private void toggle() {
        if (Mic.active) { stopService(new Intent(this,Mic.class)); return; }
        if (!ready()) return;
        Assistant.clear();
        if(headsetSelected){consent(true);return;}
        if (choices.getBoolean("voice54",false)) { permit(defaultMode()); return; }
        consent(true);
    }

    private boolean dailyEnabled() {
        // 0.29 used an unchecked opt-in. Confirm the new default once before sending.
        return choices.getBoolean("dailyAI30",true);
    }

    private String defaultMode() {
        return dailyEnabled() ? "assist-ai/3" : "assist/3";
    }

    private void consent(boolean start) {
        CheckBox ai=new CheckBox(this);
        ai.setText("常驻 AI 整理日记（额外计费）");
        ai.setChecked(dailyEnabled());
        ai.setButtonTintList(android.content.res.ColorStateList.valueOf(Color.parseColor(ACCENT)));
        ai.setTextColor(Color.parseColor(INK));
        prompt(start?"mic":"note",start?"开始聆听？":"后台 AI 整理")
            .setMessage(!start?
                "开启后，未唤醒时的转写也会另发给 DeepSeek，提取主题和待确认事项，按量计费。请先征得在场人同意。\n\n退出对话后继续整理，停止聆听后只处理已排队的片段。关闭后仅在本地建索引，语音转写仍使用云端。":
                (headsetSelected?"将持续使用耳麦板收音和播报，退出此页后仍会聆听，点停止聆听才会结束。":"")+audioNotice()+"电脑开启归档时，加密保存录音、文字和按天索引，未唤醒的话也能跨轮查询，可能包含旁人的话。手机加密保存日常转写、问答和出处，跨轮保留直到你清除聊天记录。上滑查看历史，点回答查看详情。离线只补存录音。\n\n默认开启并记住选择。未唤醒的转写会另发给 DeepSeek 提取主题和待确认事项。退出对话后继续整理，停止聆听后只处理已排队的片段。关闭后使用本地索引。")
            .setView(inset(ai)).setNeutralButton("权限",(d,w) -> open(Info.class)).setNegativeButton("取消",null)
            .setPositiveButton(start?"同意并开始":"保存",(d,w) -> {
                choices.edit().putBoolean("dailyAI30",ai.isChecked()).putBoolean("voice54",start || choices.getBoolean("voice54",false)).apply();
                if(start) permit(defaultMode());
                else toast("已保存整理偏好");
            }).show();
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
        String selected=getSharedPreferences("network",0).getString("relay","");
        Preflight.run(this,!checked,r -> {
            if(!selected.equals(getSharedPreferences("network",0).getString("relay",""))) {
                checking=false;
                check();
                return;
            }
            route=r.route;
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
            if(settings!=null && settings.showing()) fillSettings(settings);
            if (!active && now>=nextCheck) check();
            boolean unlocked=Assistant.unlocked(Main.this);
            if(!unlocked) {
                if(displayed!=-1 || loading || response.length()>0) hideConversation();
                Assistant.clear();
            } else if(!loading && displayed!=SpeechLog.revision) {
                loading=true;
                SpeechLog.load(Main.this,screen,SpeechLog.revision);
            }
            if(Assistant.draft!=null ? now>=Assistant.expiry :
                    !Assistant.last.isEmpty() && now>=Assistant.until) Assistant.clear();
            phoneActions.expire();
            shown=Assistant.draft;
            String answer=unlocked && !Assistant.inHistory?Assistant.last:"";
            if(unlocked && shown!=null) answer+="\n"+shown.optString("body");
            update(response,answer);
            response.setVisibility(answer.isEmpty()?View.GONE:View.VISIBLE);
            actions.setVisibility(unlocked && shown!=null?View.VISIBLE:View.GONE);
            boolean external=active?Mic.usingHeadset:headsetSelected;
            wakeButton.setVisibility(active && external && Mic.capturing && !Mic.reconnecting?View.VISIBLE:View.GONE);
            String awake=Mic.lastWakeAt>0 && now-Mic.lastWakeAt<6000 ? Mic.wakeLabel : "已唤醒";
            update(wakeButton,Mic.speaking?"打断播报":Mic.inChat?awake+" · 直接说话":"按键唤醒");
            wakeButton.setBackgroundColor(Color.parseColor(Mic.inChat?"#283E3C":BG));
            wakeButton.setTextColor(Color.parseColor(Mic.inChat?"#B4F3D6":ACCENT));
            wakeButton.setEnabled(!Mic.inChat || Mic.speaking);
            update(status,external?(active && !Mic.capturing?"正在连接耳麦板…":"蓝牙耳麦板"):active?"":!updateVersion.isEmpty()?"更新至 "+updateVersion:
                online || checking?"":"未连接");
            status.setVisibility(status.length()>0?View.VISIBLE:View.GONE);
            status.setTextColor(Color.parseColor(!active && !updateVersion.isEmpty()?ACCENT:MUTED));
            renderHistory(unlocked,active);
            edge.awake(unlocked && active && !Mic.reconnecting && (Mic.inChat || Mic.speaking));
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
            Assistant.UI.postDelayed(this,active?110:350);
        }
    };

    @Override protected void onResume() {
        super.onResume();
        Assistant.retryReceipts(getApplicationContext());
        FollowUp.sync(this);
        Assistant.visible=true;
        Journey.page=this;
        Conditions.resume(this);
        if(settings==null || !settings.showing()) savedFirst=-1;
        else if(savedFirst>=0) SpeechLog.requested=savedPages;
        nextCheck=0;
        refresh.run();
    }

    @Override protected void onPause() {
        // Only retain a numeric viewport while navigating from Settings.
        if(settings!=null && settings.showing() && displayed>=0 && Assistant.unlocked(this)) {
            savedFirst=-1;
            if(history.getChildCount()>0 && history.getLastVisiblePosition()<lines.getCount()-1) {
                savedFirst=history.getFirstVisiblePosition();
                savedTop=history.getChildAt(0).getTop()-history.getPaddingTop();
                savedPages=SpeechLog.requested;
            }
        }
        Assistant.UI.removeCallbacks(refresh);
        phoneActions.dismiss();
        Assistant.visible=false;
        if(Journey.page==this)Journey.page=null;
        if(privateDialog!=null){privateDialog.dismiss();privateDialog=null;}
        Assistant.clear();
        hideConversation();
        SpeechLog.clearTemporary();
        SpeechLog.requested=0;
        shown=null;
        actions.setVisibility(View.GONE);
        super.onPause();
    }

    @Override protected void onDestroy() {
        closeSettings();
        super.onDestroy();
    }

    private void permit(String mode) {
        if (Mic.active) return;
        pendingMode=mode;
        pendingHeadset=headsetSelected;
        if(pendingHeadset){
            if(!Headset.granted(this)){toast("请在耳麦中继中允许蓝牙连接");return;}
            if(Build.VERSION.SDK_INT>=33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED){
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},80);
            }else begin();
            return;
        }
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
            .putExtra("mode",pendingMode).putExtra("headset",pendingHeadset);
        pendingMode=null;
        try { startForegroundService(i); closeSettings(); }
        catch (IllegalStateException | SecurityException e) {
            Toast.makeText(this, "启动失败，请在前台确认权限后重试", Toast.LENGTH_LONG).show();
        }
    }
}
