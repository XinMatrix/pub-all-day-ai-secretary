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
    private TextView status,response,listen;
    private LinearLayout controls;
    private Meter meter;
    private InitialSetup setup;

    private final class Meter extends TextView {
        private boolean waving,waiting;
        final int[] levels=new int[25];
        final android.graphics.Paint pen=new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
        Meter(){
            super(Main.this);
            pen.setColor(Color.parseColor("#FFB9C8"));
            pen.setStrokeWidth(dp(3));
            pen.setStrokeCap(android.graphics.Paint.Cap.ROUND);
        }
        void listening(boolean active,CharSequence label){
            waiting=false;
            waving=active;
            java.util.Arrays.fill(levels,0);
            setText(active?"":label);
            setContentDescription(label.toString().trim());
            invalidate();
        }
        void loading(){
            listening(false,"");
            waiting=true;
            setContentDescription("加载中，点击停止");
        }
        void tick(int level){
            if(!waving)return;
            boolean changed=false;
            int mid=levels.length/2;
            for(int i=0;i<mid;i++){
                changed|=levels[i]!=levels[i+1];
                levels[i]=levels[levels.length-1-i]=levels[i+1];
            }
            int next=Math.min(100,Math.max(0,level)*2);
            changed|=levels[mid]!=next;
            levels[mid]=next;
            if(changed)invalidate();
        }
        @Override public void onDraw(android.graphics.Canvas c){
            if(waiting){
                float y=getHeight()/2f, r=dp(9);
                pen.setTextSize(getTextSize());
                pen.setTypeface(getTypeface());
                float x=(getWidth()-pen.measureText("加载中")-dp(10))/2f;
                pen.setColor(Color.parseColor("#654552"));
                pen.setStyle(android.graphics.Paint.Style.STROKE);
                pen.setStrokeWidth(dp(2));
                c.drawCircle(x,y,r,pen);
                pen.setColor(Color.parseColor("#FFB9C8"));
                c.drawArc(x-r,y-r,x+r,y+r,(SystemClock.elapsedRealtime()%1100)*360f/1100,100,false,pen);
                pen.setStyle(android.graphics.Paint.Style.FILL);
                pen.setTextAlign(android.graphics.Paint.Align.LEFT);
                c.drawText("加载中",x+r+dp(10),y-(pen.ascent()+pen.descent())/2,pen);
                pen.setStrokeWidth(dp(3));
                postInvalidateOnAnimation();
                return;
            }
            if(!waving){
                super.onDraw(c);
                return;
            }
            float mid=getHeight()*.5f;
            float gap=Math.min(dp(6),getWidth()/(levels.length+2f));
            for(int i=0;i<levels.length;i++){
                int offset=i-levels.length/2;
                float x=getWidth()*.5f+offset*gap;
                // A low, stationary outline between phrases. Only microphone input moves it.
                float base=dp(2)+dp(3)*(1f-Math.abs(offset)/13f)*(Math.abs(offset)%3==0?1f:.4f);
                float h=base+levels[i]*dp(11)/100f*(1-Math.abs(offset)/16f);
                c.drawLine(x,mid-h,x,mid+h,pen);
            }
        }
    }

    private String speaker(org.json.JSONObject entry){
        if(entry.has("speakerOverride"))return entry.optString("speakerOverride");
        String tag=entry.optString("speaker");
        if(SpeakerBook.person(tag))return SpeakerBook.name(tag);
        if(tag.matches("guest_[A-H]"))return "其他人 "+tag.substring(6);
        switch(tag){
            case "self":return setup==null || setup.nickname.isEmpty()?"我":setup.nickname;
            case "different":return "可能是他人";
            case "short":return "语音太短";
            case "quiet":return "声音偏轻";
            case "unknown":return "未确定";
            default:return "";
        }
    }
    private final java.util.Map<String,Long> selected=new java.util.LinkedHashMap<>();
    private LinearLayout toolbar,selectionBar;
    private TextView selectionCount;

    private void selectSpeech(org.json.JSONObject row){
        if(!Assistant.visible || !Assistant.unlocked(this))return;
        if(!SpeechLog.canMarkMine(row)){
            Toast.makeText(this,"只可多选未认准的语音，其他消息请单独修改",Toast.LENGTH_SHORT).show();
            return;
        }
        String key=row.optString("caption");
        if(selected.remove(key)==null)selected.put(key,row.optLong("at"));
        syncSelection();
    }

    private void syncSelection(){
        boolean active=!selected.isEmpty();
        toolbar.setVisibility(active?View.GONE:View.VISIBLE);
        selectionBar.setVisibility(active?View.VISIBLE:View.GONE);
        selectionCount.setText("已选 "+selected.size()+" 条");
        lines.notifyDataSetChanged();
    }

    private void endSelection(){
        if(selected.isEmpty())return;
        selected.clear();
        syncSelection();
    }

    @Override public void onBackPressed(){
        if(!selected.isEmpty())endSelection();
        else super.onBackPressed();
    }

    private boolean headsetSelected,pendingHeadset;
    private TextView boardChoice,phoneChoice;
    private AlertDialog boardDialog;
    private boolean requestBoard,wasActive,askedPermission,resumed;
    private long startingUntil,reconnectAfter;
    private int lastBadge=-1,lastButton=-1;
    private final Runnable expireStandby=()->{
        if(!resumed && !Mic.active)HeadsetStandby.release();
    };
    private WakeEdge edge;
    private ListView history;
    private SettingsMenu settings;
    private int savedFirst=-1, savedTop, savedLimit;
    private SpeechLog.History reader=new SpeechLog.History();
    private int historyLimit=SpeechLog.INITIAL;
    private boolean moreHistory;
    private int sourceTicket,returnFirst=-1,returnTop,returnCount;
    private String marked="";
    private SourceLink pendingLink;
    private boolean returningFromSource;
    private final Lines lines=new Lines();
    private final BroadcastReceiver calendarChanged=new BroadcastReceiver(){
        @Override public void onReceive(Context context,Intent intent){
            // Redraw visible rows without reloading pages or moving the viewport.
            lines.notifyDataSetChanged();
        }
    };
    private long displayed=-1, screen;
    private boolean loading;
    private LinearLayout actions;
    private boolean connected, checking, checked;
    private long nextCheck;
    private String pendingMode, wake="马斯克", issue="", updateVersion="", updateManifest="", route="";
    private org.json.JSONObject shown;
    private SharedPreferences choices;

    private final class SpeechText extends TextView {
        boolean provisional;
        private final android.graphics.Paint dash=new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
        SpeechText(){
            super(Main.this);
            dash.setColor(Color.parseColor("#BBA8EB"));
            dash.setStrokeWidth(dp(1));
            dash.setStyle(android.graphics.Paint.Style.STROKE);
            dash.setPathEffect(new android.graphics.DashPathEffect(new float[]{dp(3),dp(3)},0));
        }
        @Override protected void onDraw(android.graphics.Canvas canvas){
            super.onDraw(canvas);
            Layout layout=getLayout();
            if(!provisional || layout==null)return;
            for(int i=0;i<layout.getLineCount();i++){
                float y=Math.min(getHeight()-dp(1),getTotalPaddingTop()+layout.getLineBaseline(i)
                        +getPaint().descent()+dp(1));
                canvas.drawLine(getTotalPaddingLeft()+layout.getLineLeft(i),y,
                        getTotalPaddingLeft()+layout.getLineRight(i),y,dash);
            }
        }
    }

    private final class MessageRow extends FrameLayout {
        final LinearLayout bubble=new LinearLayout(Main.this);
        final LinearLayout footer=new LinearLayout(Main.this);
        final SpeechText body=new SpeechText();
        final TextView time=new TextView(Main.this), who=new TextView(Main.this);
        MessageRow(){
            super(Main.this);
            setPadding(0,dp(6),0,dp(6));
            bubble.setOrientation(LinearLayout.VERTICAL);
            addView(bubble);
            body.setSaveEnabled(false);
            body.setTextSize(17);
            body.setLineSpacing(dp(4),1);
            body.setTextColor(Color.parseColor(INK));
            bubble.addView(body,-2,-2);
            footer.setGravity(Gravity.BOTTOM);
            footer.setPadding(0,dp(5),0,0);
            bubble.addView(footer,-1,-2);
            time.setTextSize(12);
            footer.addView(time,-2,-2);
            who.setTextSize(12);
            who.setGravity(Gravity.END);
            who.setMaxWidth(dp(116));
            who.setMaxLines(1);
            who.setEllipsize(TextUtils.TruncateAt.END);
            who.setPaddingRelative(dp(15),0,0,0);
            footer.addView(who,new LinearLayout.LayoutParams(-2,-2,1));
        }
    }

    private final class Lines extends BaseAdapter {
        org.json.JSONArray data=new org.json.JSONArray();
        java.util.List<Mic.Partial> partials=java.util.Collections.emptyList();
        public int getCount() {return data.length()+partials.size();}
        public Object getItem(int i) {return i<data.length()?data.opt(i):partials.get(i-data.length());}
        @Override public boolean areAllItemsEnabled(){return false;}
        @Override public boolean isEnabled(int i){return i<data.length();}
        public long getItemId(int i) {return i;}
        public View getView(int i,View view,ViewGroup parent) {
            MessageRow row=view==null?new MessageRow():(MessageRow)view;
            org.json.JSONObject entry=data.optJSONObject(i);
            row.body.provisional=entry==null;
            row.body.setPadding(0,0,0,entry==null?dp(3):0);
            if(entry==null){
                // The row is not actionable or persisted until a final arrives.
                FrameLayout.LayoutParams draftStyle=new FrameLayout.LayoutParams(-2,-2,Gravity.END);
                draftStyle.setMarginStart(dp(34));
                row.bubble.setLayoutParams(draftStyle);
                row.bubble.setMinimumWidth(0);
                row.bubble.setBackground(surface("#29283A",19));
                row.bubble.setPadding(dp(16),dp(11),dp(16),dp(11));
                row.body.setText(partials.get(i-data.length()).text);
                row.footer.setVisibility(View.GONE);
                row.who.setOnClickListener(null);
                row.who.setOnLongClickListener(null);
                return row;
            }
            boolean answer=entry.optBoolean("answer");
            FrameLayout.LayoutParams style=new FrameLayout.LayoutParams(-2,-2,
                answer?Gravity.START:Gravity.END);
            style.setMarginStart(answer?0:dp(34));
            style.setMarginEnd(answer?dp(18):0);
            row.bubble.setLayoutParams(style);
            boolean highlighted=!marked.isEmpty() && marked.equals(entry.optString("caption"));
            boolean chosen=selected.containsKey(entry.optString("caption"));
            row.bubble.setBackground(answer?null:surface(chosen?"#504376":highlighted?"#524074":"#29283A",19));
            row.bubble.setPadding(dp(answer?3:16),dp(11),dp(answer?3:16),dp(11));
            boolean details=entry.has("sources") || entry.has("detail") || entry.has("reading");
            java.time.ZoneId zone=java.time.ZoneId.systemDefault();
            String stamp=entry.has("at")?ChatTime.format(entry.optLong("at"),java.time.LocalDate.now(zone),zone):"";
            String body=entry.optString("text");
            if(!answer && entry.has("caption")) body=body.replaceFirst("[。？?.]+\\s*$","");
            String hint=entry.has("reading")?"打开电脑资料页":entry.has("sources")?"查看详情与出处":"展开全文";
            if(entry.has("sources")){
                java.util.ArrayList<SourceLink> refs=SourceLink.parse(entry.optString("sources"));
                if(refs.size()==1 && SourceLink.clean(entry.optString("sources")).isEmpty()){
                    String kind=refs.get(0).kind;
                    if("voice".equals(kind))hint="查看原话";
                    if("memory".equals(kind))hint="查看记忆";
                    if("diary".equals(kind))hint="查看日记";
                }
            }
            if(entry.has("basis"))hint="依据";
            String by=answer?"":chosen?"✓ 已选":speaker(entry);
            String footer=stamp+(highlighted?"    原话 · 点此返回回答  ›":details?"    "+hint+"  ›":"");
            row.body.setText(body);
            row.time.setText(footer);
            row.time.setTextColor(Color.parseColor(details||highlighted?ACCENT:MUTED));
            boolean learned=!answer && !SpeakerBook.learned(entry).isEmpty();
            row.who.setText(by);
            row.who.setContentDescription(learned?by+"，这句话已用于声纹学习":null);
            row.who.setTextColor(Color.parseColor(learned?"#FFCF77":"我".equals(by)?ACCENT:MUTED));
            // A short utterance still needs room for the complete timestamp.
            // Only the name is allowed to ellipsize on narrow screens.
            int meta=(int)Math.ceil(row.time.getPaint().measureText(stamp))
                +Math.min(row.who.getMaxWidth(),(int)Math.ceil(Layout.getDesiredWidth(
                    row.who.getText(),row.who.getPaint()))+row.who.getPaddingStart());
            row.bubble.setMinimumWidth(by.isEmpty()?0:meta+dp(36));
            row.who.setVisibility(by.isEmpty()?View.GONE:View.VISIBLE);
            row.who.setOnClickListener(v->{
                if(!selected.isEmpty())selectSpeech(entry);
                else if(highlighted)returnToAnswer();
                else if(!entry.optString("caption").isEmpty())editSpeaker(entry,false);
                else showSpeech(entry);
            });
            row.who.setOnLongClickListener(v->{selectSpeech(entry);return true;});
            row.footer.setVisibility(by.isEmpty() && footer.isEmpty()?View.GONE:View.VISIBLE);
            return row;
        }
    }

    private void updatePreviews(long now){
        java.util.List<Mic.Partial> next=Mic.previews.current(now,null);
        if(lines.partials.equals(next))return;
        boolean follow=following();
        lines.partials=next;
        lines.notifyDataSetChanged();
        if(follow && lines.getCount()>0)history.setSelection(lines.getCount()-1);
    }

    private boolean following(){
        return lines.getCount()==0 || (marked.isEmpty() && selected.isEmpty()
                && history.getLastVisiblePosition()>=lines.getCount()-1);
    }

    private void loadHistory(){
        loading=true;
        reader.load(this,screen,SpeechLog.revision,historyLimit);
    }

    void historyFailed(long requested,long version){
        if(requested!=screen)return;
        loading=false;
        if(version==SpeechLog.revision && Assistant.visible && Assistant.unlocked(this)){
            displayed=version;
            moreHistory=false;
        }
    }

    private int anchoredPosition(org.json.JSONObject anchor,int first){
        if(anchor!=null){
            String key=anchor.optString("caption");
            for(int i=0;i<lines.data.length();i++){
                org.json.JSONObject row=lines.data.optJSONObject(i);
                if(row.optLong("at")==anchor.optLong("at") && (key.isEmpty()
                        ?row.optString("text").equals(anchor.optString("text"))
                        :key.equals(row.optString("caption"))))return i;
            }
        }
        return Math.min(first,lines.data.length()-1);
    }

    void present(long requested,long version,org.json.JSONArray items,boolean more) {
        if(requested!=screen) return;
        loading=false;
        if(version!=SpeechLog.revision || !Assistant.visible || !Assistant.unlocked(this)) return;
        boolean follow=following();
        int first=history.getFirstVisiblePosition();
        org.json.JSONObject anchor=lines.data.optJSONObject(first);
        int top=history.getChildCount()==0?0:history.getChildAt(0).getTop()-history.getPaddingTop();
        displayed=version;
        moreHistory=more;
        lines.data=items;
        lines.partials=Mic.previews.current(SystemClock.elapsedRealtime(),items);
        if(!selected.isEmpty()){
            java.util.Set<String> available=new java.util.HashSet<>();
            for(int n=0;n<items.length();n++){
                org.json.JSONObject item=items.optJSONObject(n);
                if(SpeechLog.canMarkMine(item))available.add(item.optString("caption"));
            }
            selected.keySet().retainAll(available);
            syncSelection();
        }else lines.notifyDataSetChanged();
        if(pendingLink!=null) {
            SourceLink link=pendingLink;
            pendingLink=null;
            if(!reveal())openArchive(link);
        } else if(savedFirst>=0 && savedFirst<items.length())
            history.setSelectionFromTop(savedFirst,savedTop);
        else if(follow && lines.getCount()>0)history.setSelection(lines.getCount()-1);
        else if(items.length()>0)history.setSelectionFromTop(anchoredPosition(anchor,first),top);
        savedFirst=-1;
        renderHistory(true,Mic.active);
    }

    private void renderHistory(boolean unlocked,boolean active) {
        // A pending encrypted read is not an empty conversation.
        boolean empty=unlocked && displayed==SpeechLog.revision && lines.getCount()==0 && response.length()==0;
        light.setVisibility(empty && setup.getVisibility()!=View.VISIBLE?View.VISIBLE:View.GONE);
        light.listening(active && empty);
        history.setVisibility(unlocked && lines.getCount()>0?View.VISIBLE:View.GONE);
    }

    private void hideConversation() {
        endSelection();
        screen++;
        sourceTicket++;
        marked="";
        pendingLink=null;
        returnFirst=-1;
        loading=false;
        displayed=-1;
        historyLimit=SpeechLog.INITIAL;
        reader=new SpeechLog.History();
        moreHistory=false;
        Mic.previews.clear();
        lines.partials=java.util.Collections.emptyList();
        lines.data=new org.json.JSONArray();
        lines.notifyDataSetChanged();
        response.setText("");
        updateListenTitle();
        response.setVisibility(View.GONE);
        actions.setVisibility(View.GONE);
        renderHistory(false,false);
        edge.awake(false);
    }

    private TextView center(String text,int size) {
        TextView t=label(controls,text,size);
        t.setGravity(Gravity.CENTER);
        return t;
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        choices=getSharedPreferences("choices",MODE_PRIVATE);
        headsetSelected=Mic.active?Mic.usingHeadset:choices.getBoolean("headsetDefault",true);
        requestBoard=headsetSelected && !Mic.active;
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
        controls=new LinearLayout(this);
        controls.setOrientation(LinearLayout.VERTICAL);
        controls.setPadding(0,0,0,dp(20));
        column.setOnApplyWindowInsetsListener((v,insets)->{
            column.setPadding(dp(22),dp(5)+insets.getSystemWindowInsetTop(),dp(22),0);
            controls.setPadding(0,0,0,dp(20)+insets.getSystemWindowInsetBottom());
            return insets;
        });
        column.requestApplyInsets();
        toolbar=new LinearLayout(this);
        toolbar.setGravity(Gravity.CENTER_VERTICAL|Gravity.END);
        column.addView(toolbar,-1,-2);
        LinearLayout capsule=new LinearLayout(this);
        capsule.setGravity(Gravity.CENTER);
        capsule.setBackground(surface(SOFT,24));
        capsule.setPadding(dp(3),dp(3),dp(3),dp(3));
        toolbar.addView(capsule,dp(138),dp(42));
        boardChoice=choice(capsule,"耳麦",true);
        phoneChoice=choice(capsule,"手机",false);
        toolbar.addView(new Space(this),new LinearLayout.LayoutParams(0,1,1f));
        status=label(toolbar,"",14);
        status.setLayoutParams(new LinearLayout.LayoutParams(-2,-2));
        status.setPadding(dp(12),0,dp(10),0);
        status.setMinHeight(dp(48));
        status.setGravity(Gravity.CENTER_VERTICAL);
        status.setOnClickListener(v->{
            if(!Mic.active && !updateVersion.isEmpty()) startActivity(Updater.intent(this,updateManifest));
            else options();
        });
        ImageButton gear=new ImageButton(this);
        gear.setContentDescription("设置");
        gear.setImageDrawable(icon("gear",INK));
        gear.setBackground(new android.graphics.drawable.RippleDrawable(
            android.content.res.ColorStateList.valueOf(0x27ffffff),null,surface("#FFFFFF",24)));
        gear.setOnClickListener(v->options());
        toolbar.addView(gear,dp(48),dp(48));
        selectionBar=new LinearLayout(this);
        selectionBar.setGravity(Gravity.CENTER_VERTICAL);
        selectionBar.setVisibility(View.GONE);
        column.addView(selectionBar,-1,dp(48));
        speechAction(selectionBar,"取消",false,v->endSelection());
        selectionCount=speechLabel(selectionBar,"",15,INK);
        selectionCount.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1.4f));
        speechAction(selectionBar,"改成我",false,v->{
            if(!selected.isEmpty())SpeechLog.markMine(this,new java.util.LinkedHashMap<>(selected));
            endSelection();
        });
        setup=new InitialSetup(this,choices);
        LinearLayout.LayoutParams setupBounds=new LinearLayout.LayoutParams(-1,-2);
        setupBounds.topMargin=dp(8);
        column.addView(setup,setupBounds);
        FrameLayout content=new FrameLayout(this);
        column.addView(content,new LinearLayout.LayoutParams(-1,0,1));
        light=new VoiceLight(this);
        light.setVisibility(View.GONE);
        content.addView(light,new FrameLayout.LayoutParams(-1,dp(270),Gravity.CENTER));
        history=new ListView(this);
        history.setAdapter(lines);
        history.setOnItemLongClickListener((p,v,i,id)->{
            org.json.JSONObject row=lines.data.optJSONObject(i);
            if(row==null || row.optBoolean("answer") || !marked.isEmpty())return false;
            selectSpeech(row);
            return true;
        });
        history.setOnItemClickListener((p,v,i,id)->{
            org.json.JSONObject row=lines.data.optJSONObject(i);
            if(row==null || !Assistant.visible || !Assistant.unlocked(this))return;
            if(!selected.isEmpty()){
                selectSpeech(row);
            } else if(!marked.isEmpty() && marked.equals(row.optString("caption"))){
                returnToAnswer();
            } else if(!row.optBoolean("answer")){
                showSpeech(row);
            } else if(row.has("reading")){
                openReading(row.optString("reading"));
            } else if(row.has("detail") || row.has("sources")){
                String full=row.optString("detail");
                if(full.isEmpty() && row.optString("sources").startsWith("[voice/"))full=row.optString("text");
                showSources(full,row.optString("sources"),row.optJSONObject("basis"));
            }
        });
        history.setOnScrollListener(new AbsListView.OnScrollListener(){
            boolean browsing;
            public void onScrollStateChanged(AbsListView v,int state){
                browsing=state!=SCROLL_STATE_IDLE;
                if(browsing)onScroll(v,history.getFirstVisiblePosition(),0,lines.getCount());
            }
            public void onScroll(AbsListView v,int first,int count,int total){
                if(browsing && first==0 && total>0 && !v.canScrollVertically(-1)
                        && moreHistory && !loading && displayed==SpeechLog.revision
                        && Assistant.visible && Assistant.unlocked(Main.this)){
                    moreHistory=false;
                    historyLimit+=SpeechLog.STEP;
                    loadHistory();
                }
            }
        });
        history.setDivider(null);
        history.setSelector(new android.graphics.drawable.ColorDrawable(Color.TRANSPARENT));
        history.setVerticalScrollBarEnabled(false);
        history.setStackFromBottom(true);
        // present() follows new messages explicitly. Auto-follow would override a source jump
        // when older rows are prepended while the answer is at the bottom.
        history.setTranscriptMode(AbsListView.TRANSCRIPT_MODE_DISABLED);
        history.setClipToPadding(false);
        history.setCacheColorHint(Color.TRANSPARENT);
        history.setPadding(0,0,0,dp(98));
        history.setSaveEnabled(false);
        FrameLayout.LayoutParams bounds=new FrameLayout.LayoutParams(-1,-1);
        bounds.topMargin=dp(8);
        content.addView(history,bounds);
        // Let the list paint under the floating controls, reserving enough
        // scroll range to move the last message completely above them.
        content.addView(controls,new FrameLayout.LayoutParams(-1,-2,Gravity.BOTTOM));
        controls.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,oright,ob)->{
            int space=b-t+dp(14);
            if(history.getPaddingBottom()!=space) history.setPadding(0,0,0,space);
        });
        response=center("",18);
        response.setBackground(surface("#F01B1D25",16));
        response.setPadding(dp(12),dp(8),dp(12),dp(8));
        response.setMaxHeight(getResources().getDisplayMetrics().heightPixels/3);
        response.setMovementMethod(new android.text.method.ScrollingMovementMethod());
        response.setGravity(Gravity.START);
        response.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        response.setSaveEnabled(false);
        response.setOnClickListener(v -> {
            if(!Assistant.sources.isEmpty() && Assistant.unlocked(this) && SystemClock.elapsedRealtime()<Assistant.until){
                showSources("",Assistant.sources,null);
                return;
            }
            if (Assistant.reading!=null) {phoneActions.select(Assistant.reading);return;}
            org.json.JSONObject item=Assistant.selected;
            if (item!=null && Assistant.unlocked(this) && SystemClock.elapsedRealtime()<Assistant.until) {
                startActivity(new Intent(this,Notes.class).putExtra("focus",item.optString("id")));
            } else if (Assistant.draft==null) Assistant.clear();
        });
        actions=new LinearLayout(this);
        controls.addView(actions,-1,-2);
        button(actions,"放弃",v -> {
            if (!Assistant.sending && shown==Assistant.draft) Assistant.clear();
        }).setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
        LinearLayout.LayoutParams approve=new LinearLayout.LayoutParams(0,-2,2);
        approve.leftMargin=dp(8);
        button(actions,"确认存到电脑",v -> {
            if (shown!=null) Tasks.submit(getApplicationContext(),"",shown);
        }).setLayoutParams(approve);
        meter=new Meter();
        listen=meter;
        listen.setGravity(Gravity.CENTER);
        listen.setTextSize(16);
        listen.setSingleLine(true);
        listen.setHorizontallyScrolling(false);
        listen.setEllipsize(TextUtils.TruncateAt.START);
        listen.setSaveEnabled(false);
        listen.setPadding(dp(18),0,dp(18),0);
        listen.setElevation(dp(7));
        int height=Math.max(dp(60),listen.getLineHeight()+dp(34));
        controls.addView(listen,-1,height);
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

    private boolean reveal(){
        for(int i=0;i<lines.data.length();i++){
            if(marked.equals(lines.data.optJSONObject(i).optString("caption"))){
                lines.notifyDataSetChanged();
                positionAfterLayout(i,dp(40));
                return true;
            }
        }
        return false;
    }

    private void positionAfterLayout(int index,int offset){
        long epoch=screen;
        String target=marked;
        history.setSelectionFromTop(index,offset);
        history.post(()->{
            if(epoch==screen && target.equals(marked) && index<lines.getCount() && Assistant.visible)
                history.setSelectionFromTop(index,offset);
        });
    }

    private void returnToAnswer(){
        marked="";
        lines.notifyDataSetChanged();
        if(returnFirst>=0)positionAfterLayout(Math.max(0,returnFirst+lines.getCount()-returnCount),returnTop);
        returnFirst=-1;
    }

    void located(SourceLink link,SourceLink.Hit hit,long epoch,int ticket){
        if(epoch!=screen || ticket!=sourceTicket || !Assistant.visible || !Assistant.unlocked(this))return;
        if(hit==null){openArchive(link);return;}
        returnFirst=history.getFirstVisiblePosition();
        returnTop=history.getChildCount()==0?0:history.getChildAt(0).getTop()-history.getPaddingTop();
        returnCount=lines.getCount();
        marked=hit.caption;
        if(!reveal()){
            pendingLink=link;
            // A citation may explicitly jump past the current 100+20n window.
            int extra=Math.max(0,hit.depth-SpeechLog.INITIAL);
            int steps=(extra+SpeechLog.STEP-1)/SpeechLog.STEP;
            historyLimit=Math.max(historyLimit,SpeechLog.INITIAL+steps*SpeechLog.STEP);
            if(!loading)loadHistory();
            else SpeechLog.revision++;
        }
    }

    private void openArchive(SourceLink link){
        if(!Assistant.visible || !Assistant.unlocked(this))return;
        marked="";
        returnFirst=-1;
        returningFromSource=true;
        if("memory".equals(link.kind)){
            startActivity(new Intent(this,PcMemoriesPage.class).putExtra("memoryId",link.uid)
                .putExtra("revision",link.version));
        }else if("task".equals(link.kind)){
            startActivity(new Intent(this,Today.class));
        }else{
            startActivity(new Intent(this,Today.class).putExtra("journalDay",link.day)
                .putExtra("journalUid","voice".equals(link.kind)?link.uid:""));
        }
    }

    private void follow(SourceLink link,String quote){
        if(!Assistant.visible || !Assistant.unlocked(this))return;
        sourceTicket++;
        if("voice".equals(link.kind))SpeechLog.locate(this,link,quote,screen,sourceTicket);
        else openArchive(link);
    }

    private static String fullTime(org.json.JSONObject row){
        return row.has("at")?new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm:ss",java.util.Locale.CHINA)
            .format(new java.util.Date(row.optLong("at"))):"时间未保存";
    }

    private void editSpeaker(org.json.JSONObject row,boolean rename){
        if(!Assistant.visible || !Assistant.unlocked(this))return;
        ScrollView scroll=new ScrollView(this);
        LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(22),0,dp(22),dp(8));
        scroll.addView(box);
        String who=speaker(row);
        boolean linked=SpeakerBook.known(row.optString("speaker"));
        boolean protectedRow=linked || !SpeakerBook.learned(row).isEmpty();
        if(rename || protectedRow)speechLabel(box,rename?"同步修改同一编号的称呼":
            !SpeakerBook.learned(row).isEmpty()?"修改会同时撤回这条学习样本":"仅修改这一条，取消原关联",14,MUTED);
        LinearLayout options=speechSection(box,4,null);
        options.setOrientation(LinearLayout.HORIZONTAL);
        options.setVisibility(rename?View.GONE:View.VISIBLE);
        EditText name=new EditText(this);
        inputStyle(name);
        name.setSingleLine(true);
        name.setSaveEnabled(false);
        name.setHint("输入姓名或称呼");
        name.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        name.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_DONE |
                android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        name.setFilters(new InputFilter[]{new InputFilter.LengthFilter(16)});
        name.setText(rename && who.startsWith("发言者 ")?"":who);
        name.setSelectAllOnFocus(true);
        LinearLayout.LayoutParams nameLayout=new LinearLayout.LayoutParams(-1,-2);
        nameLayout.topMargin=dp(12);
        box.addView(name,nameLayout);
        AlertDialog dialog=prompt("mic",rename?"统一改名":"修改发言人").setView(scroll)
            .setNeutralButton(rename?"恢复编号":"恢复自动",(d,w)->{
                if(rename)SpeakerBook.edit(this,row,"rename","");
                else SpeechLog.setSpeaker(this,row,"");
            })
            .setNegativeButton("取消",null).setPositiveButton("保存",null).create();
        privateDialog=dialog;
        if(!rename){
            String[] labels={"我","其他人","未确定"};
            Runnable highlight=()->{
                for(int i=0;i<options.getChildCount();i++){
                    TextView button=(TextView)options.getChildAt(i);
                    boolean active=labels[i].equals(name.getText().toString().trim());
                    button.setSelected(active);
                    button.setText((active?"✓ ":"")+labels[i]);
                    button.setTextColor(Color.parseColor(active?DARK:INK));
                    button.setBackground(surface(active?ACCENT:SOFT,15));
                }
            };
            for(String option:labels){
                speechAction(options,option,false,v->{
                    name.setText(option);
                    name.selectAll();
                    v.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
                    if(!protectedRow){
                        for(int n=0;n<options.getChildCount();n++)options.getChildAt(n).setEnabled(false);
                        name.setEnabled(false);
                        v.postDelayed(()->{
                            if(dialog.isShowing() && name.getText().toString().equals(option))
                                dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
                        },190);
                    }
                });
                TextView item=(TextView)options.getChildAt(options.getChildCount()-1);
                item.setContentDescription(option);
                item.setMinHeight(dp(48));
            }
            name.addTextChangedListener(new TextWatcher(){
                public void beforeTextChanged(CharSequence s,int a,int b,int c){}
                public void onTextChanged(CharSequence s,int a,int b,int c){highlight.run();}
                public void afterTextChanged(Editable s){}
            });
            highlight.run();
        }
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{
            String value=name.getText().toString().replaceAll("[\\p{Cc}\\p{Cf}]","").trim();
            if(value.isEmpty()){name.setError("请选择或填写发言人");return;}
            if(rename)SpeakerBook.edit(this,row,"rename",value);
            else if(!value.equals(who))SpeakerBook.edit(this,row,"incorrect",value);
            dialog.dismiss();
        });
    }

    private LinearLayout speechSection(LinearLayout parent,int gap,String color){
        LinearLayout section=new LinearLayout(this);
        section.setOrientation(LinearLayout.VERTICAL);
        section.setGravity(Gravity.CENTER_HORIZONTAL);
        LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);
        lp.topMargin=dp(gap);
        if(color!=null){
            section.setBackground(surface(color,19));
            section.setPadding(dp(16),dp(10),dp(16),dp(12));
        }
        parent.addView(section,lp);
        return section;
    }

    private TextView speechLabel(LinearLayout parent,String text,int size,String color){
        TextView t=label(parent,text,size);
        t.setTextColor(Color.parseColor(color));
        t.setGravity(Gravity.CENTER);
        t.setTextAlignment(View.TEXT_ALIGNMENT_CENTER);
        t.setPadding(0,dp(3),0,dp(3));
        return t;
    }

    private void speechAction(LinearLayout parent,String title,boolean gold,View.OnClickListener click){
        TextView action=speechLabel(parent,title,14,gold?"#FFCF77":ACCENT);
        LinearLayout.LayoutParams cell=new LinearLayout.LayoutParams(0,-2,1);
        if(parent.getChildCount()>1)cell.setMarginStart(dp(7));
        action.setLayoutParams(cell);
        action.setMinHeight(dp(44));
        action.setBackground(surface(gold?"#392F25":"#302D43",15));
        action.setOnClickListener(click);
    }

    private void speechText(LinearLayout parent,String text,int size,String color){
        TextView line=speechLabel(parent,text,size,color);
        line.setTextIsSelectable(true);
        line.setLineSpacing(dp(4),1);
        if(text.length()>36){
            line.setGravity(Gravity.START);
            line.setTextAlignment(View.TEXT_ALIGNMENT_VIEW_START);
        }
    }

    private void showSpeech(org.json.JSONObject row){
        LinearLayout root=new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(18),dp(18),dp(18),dp(16));
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        LinearLayout heading=new LinearLayout(this);
        heading.setGravity(Gravity.CENTER);
        root.addView(heading,-1,-2);
        ImageView mic=new ImageView(this);
        mic.setImageDrawable(icon("mic",ACCENT));
        heading.addView(mic,dp(21),dp(21));
        TextView title=speechLabel(heading,"语音详情",18,ACCENT);
        title.setLayoutParams(new LinearLayout.LayoutParams(-2,-2));
        title.setPadding(dp(7),0,0,0);

        ScrollView page=new ScrollView(this);
        page.setVerticalScrollBarEnabled(false);
        LinearLayout.LayoutParams area=new LinearLayout.LayoutParams(-1,-2,1);
        area.topMargin=dp(12);
        area.bottomMargin=dp(12);
        root.addView(page,area);
        LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        page.addView(box,-1,-2);
        String who=speaker(row),learned=SpeakerBook.learned(row);
        boolean named=SpeakerBook.known(row.optString("speaker")) && !row.has("speakerOverride");
        boolean trained=!learned.isEmpty();
        String person=who.isEmpty()?"未确定":who;
        if(row.has("speakerOverride"))person+=" · 手动";
        if(trained)person+=" · 已学习";
        TextView author=speechLabel(box,person,19,trained?"#FFCF77":INK);
        author.setTypeface(android.graphics.Typeface.create("sans-serif-medium",0));
        speechLabel(box,fullTime(row),13,MUTED);

        LinearLayout main=speechSection(box,13,"#29273B");
        speechLabel(main,"整理后",13,ACCENT);
        speechText(main,row.optString("text").replaceFirst("[。？?.]+\\s*$",""),18,INK);
        View divider=new View(this);
        divider.setBackgroundColor(Color.parseColor("#454258"));
        LinearLayout.LayoutParams rule=new LinearLayout.LayoutParams(-1,dp(1));
        rule.setMargins(dp(6),dp(11),dp(6),dp(9));
        main.addView(divider,rule);
        speechLabel(main,"原始转写",13,MUTED);
        speechText(main,row.optString("raw","这条旧消息未单独保存原始转写"),15,"#D7D5E4");

        if(!row.optString("caption").isEmpty()){
            LinearLayout actions=speechSection(box,12,null);
            actions.setOrientation(LinearLayout.HORIZONTAL);
            if(SpeechLog.canMarkMine(row)){
                speechAction(actions,"改成我",false,v->{
                    privateDialog.dismiss();
                    java.util.Map<String,Long> one=new java.util.HashMap<>();
                    one.put(row.optString("caption"),row.optLong("at"));
                    SpeechLog.markMine(this,one);
                });
                TextView quick=(TextView)actions.getChildAt(0);
                quick.setBackground(surface(ACCENT,15));
                quick.setTextColor(Color.parseColor(DARK));
            }
            speechAction(actions,SpeechLog.canMarkMine(row)?"其他发言人":"改发言人",false,v->{privateDialog.dismiss();editSpeaker(row,false);});
            if(named)speechAction(actions,"统一改名",false,v->{privateDialog.dismiss();editSpeaker(row,true);});
            if(trained)speechAction(actions,"撤回学习",true,v->{
                privateDialog.dismiss();
                privateDialog=prompt("mic","撤回这条声纹学习？")
                    .setMessage("只撤回声音样本，原话和发言人保持不变。")
                    .setNegativeButton("取消",null)
                    .setPositiveButton("撤回",(d,w)->SpeakerBook.edit(this,row,"withdraw","")).create();
                privateDialog.show();
            });
        }
        String uid=row.optString("sourceUid");
        LinearLayout references=speechSection(box,15,null);
        speechLabel(references,"引用这句话的回答",14,ACCENT);
        TextView note=speechLabel(references,uid.isEmpty()?"暂无可查的引用":"正在查找…",13,MUTED);
        final AlertDialog dialog=new AlertDialog.Builder(this,android.R.style.Theme_Material_Dialog_Alert)
            .setView(root).create();
        privateDialog=dialog;
        TextView close=speechLabel(root,"关闭",16,DARK);
        close.setMinHeight(dp(48));
        close.setBackground(surface(ACCENT,22));
        close.setOnClickListener(v->dialog.dismiss());
        Window window=dialog.getWindow();
        window.setBackgroundDrawable(surface(PANEL,28));
        window.getDecorView().setPadding(0,0,0,0);
        window.setDimAmount(.65f);
        window.setGravity(Gravity.CENTER);
        dialog.show();
        window.setLayout(Math.min(dp(420),getResources().getDisplayMetrics().widthPixels-dp(36)),-2);
        if(uid.isEmpty())return;
        SpeechLog.citations(this,uid,rows->{
            if(!dialog.isShowing() || privateDialog!=dialog || !Assistant.visible || !Assistant.unlocked(this))return;
            if(rows==null || rows.length()==0){
                note.setText(rows==null?"暂时无法读取聊天记录":"暂未被引用");
                return;
            }
            note.setText("共 "+rows.length()+" 条，点开查看依据");
            for(int i=0;i<rows.length();i++){
                org.json.JSONObject answer=rows.optJSONObject(i);
                LinearLayout block=new LinearLayout(this);
                block.setOrientation(LinearLayout.VERTICAL);
                block.setPadding(dp(13),dp(8),dp(13),dp(8));
                block.setBackground(surface(SOFT,16));
                LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
                p.topMargin=dp(8);
                references.addView(block,p);
                speechLabel(block,fullTime(answer)+"    ›",13,MUTED);
                TextView summary=speechLabel(block,answer.optString("text"),15,INK);
                summary.setMaxLines(3);
                summary.setEllipsize(TextUtils.TruncateAt.END);
                block.setOnClickListener(v->{
                    dialog.dismiss();
                    showSources(answer.optString("detail",answer.optString("text")),
                        answer.optString("sources"),answer.optJSONObject("basis"));
                });
            }
        });
    }

    private void showBasis(org.json.JSONObject basis,java.util.ArrayList<SourceLink> links){
        ScrollView page=new ScrollView(this);
        LinearLayout content=new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(20),dp(6),dp(20),dp(8));
        page.addView(content);
        label(content,basis.optString("summary"),16).setTextIsSelectable(true);
        org.json.JSONArray entries=basis.optJSONArray("entries");
        for(int i=0;i<links.size();i++){
            SourceLink link=links.get(i);
            org.json.JSONObject entry=entries.optJSONObject(i);
            if(entry==null)continue;
            LinearLayout item=new LinearLayout(this);
            item.setOrientation(LinearLayout.VERTICAL);
            item.setPadding(dp(14),dp(9),dp(14),dp(9));
            item.setBackground(surface(SOFT,18));
            LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
            p.topMargin=dp(12);
            content.addView(item,p);
            String quote=entry.optString("quote");
            TextView title=label(item,entry.optString("label")+"  ·  "+("memory".equals(link.kind)?"电脑记忆":"语音原话")+"  ›",15);
            title.setTextColor(Color.parseColor(ACCENT));
            label(item,quote,16);
            label(item,link.day+"  "+link.time,13);
            item.setOnClickListener(v->{privateDialog.dismiss();follow(link,quote);});
        }
        privateDialog=prompt("note","记忆依据").setView(page).setPositiveButton("关闭",null).create();
        privateDialog.show();
    }

    // The opaque link works only through the paired TLS connection.
    private void openReading(String token){
        if(!token.matches("[a-f0-9]{32}") || !Assistant.unlocked(this))return;
        long screen=Assistant.screen;
        if(privateDialog!=null)privateDialog.dismiss();
        AlertDialog dialog=prompt("note","电脑资料页").setMessage("正在连接电脑…")
            .setNegativeButton("关闭",null).setPositiveButton("刷新",(d,w)->openReading(token)).create();
        privateDialog=dialog;
        dialog.show();
        fetchReading(token,dialog,screen,SystemClock.elapsedRealtime()+60000);
    }

    private void fetchReading(String token, AlertDialog dialog, long screen, long deadline){
        if(!dialog.isShowing() || dialog!=privateDialog || screen!=Assistant.screen
                || !Assistant.visible || !Assistant.unlocked(this))return;
        new Thread(()->{
            org.json.JSONObject response;
            try{
                response=Today.call(getApplicationContext(),new org.json.JSONObject().put("op","reading").put("token",token));
            }catch(Exception e){response=new org.json.JSONObject();}
            final org.json.JSONObject result=response;
            runOnUiThread(()->{
                if(!dialog.isShowing() || dialog!=privateDialog || screen!=Assistant.screen
                        || !Assistant.visible || !Assistant.unlocked(this))return;
                String state=result.optString("state");
                if(!"ready".equals(state) || result.optString("html").isEmpty()){
                    if("pending".equals(state) && SystemClock.elapsedRealtime()<deadline){
                        dialog.setMessage("电脑正在整理，完成后会自动显示。");
                        history.postDelayed(()->fetchReading(token,dialog,screen,deadline),2500);
                        return;
                    }
                    dialog.setMessage("pending".equals(state)?"电脑还在整理，稍后点刷新。":
                        "missing".equals(state)?"没有找到完成的网页，请让秘书重新整理。":"暂时连不上电脑，请稍后刷新。");
                    return;
                }
                dialog.dismiss();
                android.webkit.WebView page=new android.webkit.WebView(this);
                android.webkit.WebSettings opts=page.getSettings();
                opts.setJavaScriptEnabled(false);
                opts.setAllowFileAccess(false);
                opts.setAllowContentAccess(false);
                opts.setBlockNetworkLoads(true);
                opts.setCacheMode(android.webkit.WebSettings.LOAD_NO_CACHE);
                page.setWebViewClient(new android.webkit.WebViewClient(){
                    @Override public boolean shouldOverrideUrlLoading(android.webkit.WebView w,android.webkit.WebResourceRequest r){return true;}
                });
                privateDialog=prompt("note","电脑资料页").setView(page).setPositiveButton("关闭",null).create();
                privateDialog.setOnDismissListener(d->page.destroy());
                privateDialog.show();
                page.loadData(android.util.Base64.encodeToString(result.optString("html").getBytes(
                    java.nio.charset.StandardCharsets.UTF_8),android.util.Base64.NO_WRAP),"text/html","base64");
            });
        },"secretary-reading").start();
    }

    private void showSources(String detail,String sources,org.json.JSONObject basis){
        java.util.ArrayList<SourceLink> refs=SourceLink.parse(sources);
        if(basis!=null && basis.optJSONArray("entries")!=null && !refs.isEmpty()
                && basis.optJSONArray("entries").length()==refs.size()){
            showBasis(basis,refs);
            return;
        }
        String other=SourceLink.clean(sources);
        String full=SourceLink.clean(detail);
        if(refs.size()==1 && other.isEmpty() && !"task".equals(refs.get(0).kind)){
            follow(refs.get(0),full);
            return;
        }
        ScrollView page=new ScrollView(this);
        LinearLayout content=new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(22),dp(10),dp(22),dp(14));
        page.addView(content);
        if(!full.isEmpty())label(content,full,16).setTextIsSelectable(true);
        if(!refs.isEmpty())label(content,"相关记录",14);
        for(SourceLink link:refs) {
            button(content,link.title()+"  ›",v->{privateDialog.dismiss();follow(link,"");});
        }
        if(!other.isEmpty())label(content,other,15).setTextIsSelectable(true);
        if(content.getChildCount()==0)label(content,"这条旧记录没有可定位的出处。",15);
        privateDialog=prompt("note","回答详情").setView(page)
            .setPositiveButton("关闭",null).create();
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
        if(testing())return true;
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
        String selected=selectedMode();
        if(!menu.needsRows(connection,live+"/"+headsetSelected+"/"+menu.extra+"/"+updateVersion+(menu.extra?"":selected))) {
            menu.showMode(selected,live);
            return;
        }
        if(live) {
            menu.section("正在聆听");
            menu.row("pause","打断播报","",Mic::requestCut);
            menu.row("stop","结束这轮对话","继续聆听，等待下次唤醒",Mic::requestLeave);
        }
        menu.section("常用");
        menu.row("wave","耳麦音量","耳机播放和麦克风收音",this::volumeDialog);
        menu.row("gear","初始设置","称呼、声纹和收音测试",()->{
            if(Mic.active || startingUntil>SystemClock.elapsedRealtime()){toast("请先停止聆听");return;}
            closeSettings();setup.display();
        });
        menu.row("search","搜索与记忆","",this::ask);
        menu.row("calendar","今天与提醒","主动建议 · 日程 · 待办",()->open(Today.class));
        menu.row("bell","微信耳麦播报",Inbox.broadcastStatus(this),()->open(Inbox.class));
        menu.row("shield","管理权限","",()->open(Info.class));
        menu.row("mic","我的声纹",live?"停止聆听后录入":"",()->{
            if(Mic.active)toast("请先停止聆听");
            else open(MyVoice.class);
        });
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
                ()->startActivity(Updater.intent(this,updateManifest)));
            menu.section("聆听");
            menu.row("wave","耳麦中继",headsetSelected?"已选蓝牙耳麦板":"当前使用手机",
                ()->startActivityForResult(new Intent(this,Headset.class),81));
        } else menu.section("聆听");
        menu.row("mic",menu.extra?"收起其他方式":"其他聆听方式",
            menu.extra?"仅按需选择一种":selected.isEmpty()?"默认自动录音、筛选记忆、整理和备份":Mode.valueOf(selected).title,
            ()->{menu.extra=!menu.extra;fillSettings(menu);});
        if(menu.extra) {
            for(Mode mode:Mode.values()) menu.modeRow(mode.name(),mode.icon,mode.title,mode.detail,live);
            menu.showMode(selected,live);
        }
        menu.section("本机数据");
        menu.row("trash","清除手机对话记录","",this::clearHistory);
    }

    private enum Mode {
        TEMP("clock","临时语音对话","不存录音和聊天 · 最多 10 分钟","cloud-barge-chat"),
        SOUND("wave","只测声音","不保存 · 最多 10 分钟","local"),
        RECORD("record","仅在电脑保存录音","离线时手机加密暂存","record");
        final String icon,title,detail,protocol;
        Mode(String icon,String title,String detail,String protocol) {
            this.icon=icon;this.title=title;this.detail=detail;this.protocol=protocol;
        }
    }

    private String selectedMode() {
        boolean live=Mic.active;
        String value=live?Mic.listeningMode:choices.getString("nextListeningMode","");
        if(value.isEmpty())return "";
        for(Mode mode:Mode.values()) {
            if(live ? mode.protocol.equals(value) : mode.name().equals(value))
                return mode.name();
        }
        return "";
    }

    void chooseMode(String key) {
        if(!Mic.active)choices.edit().putString("nextListeningMode",key).apply();
        if(settings!=null) settings.showMode(selectedMode(),Mic.active);
        updateListenTitle();
    }

    private TextView choice(LinearLayout capsule,String name,boolean board){
        TextView v=label(capsule,name,14);
        v.setGravity(Gravity.CENTER);
        v.setLayoutParams(new LinearLayout.LayoutParams(0,-1,1));
        v.setPadding(0,0,0,0);
        v.setSingleLine();
        v.setOnClickListener(view->{
            if(testing())return;
            if(startingUntil>SystemClock.elapsedRealtime())return;
            if(board==headsetSelected){
                if(board && !Mic.active && !HeadsetStandby.ready())connectBoard(true);
                return;
            }
            boolean live=Mic.active;
            switchPrompt=prompt(board?"wave":"mic","是否切换到"+name+"？")
                .setMessage(live?"切换会停止本次聆听，之后可重新开始。":
                    board?"将连接蓝牙主板，用耳麦收音和播放。":"将断开耳麦，用手机收音和播放。")
                .setNegativeButton("取消",null).setPositiveButton(live?"停止并切换":"切换",(d,w)->{
                    if(!live && Mic.active)return;
                    if(Mic.active)stopService(new Intent(this,Mic.class));
                    selectDevice(board);
                }).show();
        });
        return v;
    }
    private void paintChoice(TextView v,boolean selected){
        v.setSelected(selected);
        v.setTextColor(Color.parseColor(selected?DARK:MUTED));
        v.setTypeface(selected?android.graphics.Typeface.DEFAULT_BOLD:android.graphics.Typeface.DEFAULT);
        v.setBackground(selected?surface(ACCENT,22):null);
    }
    private AlertDialog switchPrompt;
    private void volumeDialog(){
        LinearLayout levels=new LinearLayout(this);
        levels.setOrientation(LinearLayout.VERTICAL);
        levels.setPadding(dp(24),0,dp(24),0);
        label(levels,"耳机播放",17);
        Headset.slider(this,levels,"gain",-12,20,-12);
        label(levels,"麦克风收音",17);
        Headset.slider(this,levels,"micGain",0,18,HeadsetInput.DEFAULT_DB);
        label(levels,"调节后立即生效并保存。建议从低音量开始。",13);
        prompt("wave","耳麦音量").setView(levels).setPositiveButton("完成",null).show();
    }
    private Boolean switching;
    private TextView linkText;
    private ProgressBar linkSpinner;
    private boolean phoneReady,standbyPaused;
    private String phoneFailure="";
    private void dismissConnection(){
        AlertDialog old=boardDialog;
        boardDialog=null;
        linkText=null;
        linkSpinner=null;
        if(old!=null)old.dismiss();
    }
    private void cancelSwitch(){
        if(Boolean.TRUE.equals(switching)){
            HeadsetStandby.release();
            standbyPaused=true;
        }
        switching=null;
        requestBoard=false;
        dismissConnection();
    }
    private void commitDevice(boolean board){
        if(board!=headsetSelected)setup.changedDevice();
        headsetSelected=board;
        standbyPaused=false;
        choices.edit().putBoolean("headsetDefault",board).apply();
        pendingMode=null;
        switching=null;
        requestBoard=false;
        if(!board)HeadsetStandby.release();
        dismissConnection();
        lastBadge=-1;
        deviceState(SystemClock.elapsedRealtime(),Mic.active);
        updateListenTitle();
    }
    private void selectDevice(boolean board){
        dismissConnection();
        standbyPaused=false;
        switching=board;
        pendingMode=null;
        requestBoard=board;
        if(!board)openConnection(false);
        else deviceState(SystemClock.elapsedRealtime(),Mic.active);
    }
    private void connectBoard(boolean manual){
        if(!resumed || Mic.active || askedPermission || boardDialog!=null)return;
        standbyPaused=false;
        requestBoard=false;
        switching=true;
        if(!Headset.granted(this)){
            boardDialog=prompt("wave","连接蓝牙耳麦").setMessage("请打开蓝牙并允许访问附近设备。连接后不会自动开麦。")
                .setNegativeButton(headsetSelected?"使用手机":"取消",(d,w)->{
                    cancelSwitch();
                    if(headsetSelected)phoneChoice.performClick();
                })
                .setPositiveButton("允许并连接",(d,w)->{
                    dismissConnection();
                    askedPermission=true;
                    requestPermissions(Headset.permissions(),81);
                }).create();
            boardDialog.setOnCancelListener(d->cancelSwitch());
            boardDialog.show();
            return;
        }
        HeadsetStandby.connect(this,manual);
        openConnection(true);
    }
    private void openConnection(boolean board){
        LinearLayout line=new LinearLayout(this);
        line.setGravity(Gravity.CENTER_VERTICAL);
        line.setPadding(dp(24),dp(10),dp(24),dp(20));
        linkSpinner=new ProgressBar(this,null,android.R.attr.progressBarStyleSmall);
        linkSpinner.setIndeterminateTintList(android.content.res.ColorStateList.valueOf(Color.parseColor(ACCENT)));
        LinearLayout.LayoutParams size=new LinearLayout.LayoutParams(dp(22),dp(22));
        size.rightMargin=dp(12);
        line.addView(linkSpinner,size);
        linkText=label(line,"正在连接",17);
        linkText.setTextColor(Color.parseColor(INK));
        linkText.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
        linkText.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        AlertDialog current=prompt(board?"wave":"mic",board?"连接蓝牙耳麦":"切换到手机")
            .setView(line).setNegativeButton("取消",(d,w)->cancelSwitch())
            .setPositiveButton("确定",null).create();
        boardDialog=current;
        current.setCanceledOnTouchOutside(false);
        current.setOnCancelListener(d->cancelSwitch());
        current.show();
        Button confirm=current.getButton(AlertDialog.BUTTON_POSITIVE);
        confirm.setVisibility(View.GONE);
        confirm.setOnClickListener(v->{
            if(current!=boardDialog)return;
            if(board?HeadsetStandby.ready():phoneReady){
                if(!Mic.active)commitDevice(board);
            }else if(board){
                HeadsetStandby.connect(this,true);
                showConnection(false,true,"");
            }else{
                checkPhone(current);
            }
        });
        if(!board)checkPhone(current);
        else refreshConnection();
    }
    private void checkPhone(AlertDialog current){
        phoneReady=false;
        phoneFailure="";
        showConnection(false,true,"");
        Preflight.run(this,false,r->{
            if(current!=boardDialog || isDestroyed() || isFinishing())return;
            phoneReady=r.connected;
            phoneFailure=r.connected?"":r.summary==null || r.summary.isEmpty()?"未能连接电脑，请检查网络。":r.summary;
            refreshConnection();
        });
    }
    private void showConnection(boolean ready,boolean busy,String error){
        if(boardDialog==null || linkText==null)return;
        boolean waiting=!ready && busy;
        linkSpinner.setVisibility(waiting?View.VISIBLE:View.GONE);
        update(linkText,ready?"连接成功":waiting?"正在连接":error);
        Button confirm=boardDialog.getButton(AlertDialog.BUTTON_POSITIVE);
        confirm.setVisibility(waiting?View.GONE:View.VISIBLE);
        confirm.setEnabled(!waiting && !Mic.active);
        update(confirm,ready?"确定":"重试");
    }
    private void refreshConnection(){
        if(boardDialog==null || linkText==null || switching==null)return;
        if(switching)showConnection(HeadsetStandby.ready(),HeadsetStandby.busy(),HeadsetStandby.status());
        else showConnection(phoneReady,phoneFailure.isEmpty(),phoneFailure);
    }
    private void deviceState(long now,boolean active){
        if(setup.running)return;
        if(active)startingUntil=0;
        if(wasActive && !active)reconnectAfter=now+1200;
        wasActive=active;
        boolean idle=!active && now>=startingUntil && now>=reconnectAfter;
        boolean boardWanted=switching!=null?switching:headsetSelected;
        if(boardWanted && idle && resumed && !askedPermission && Assistant.unlocked(this)){
            if(requestBoard)connectBoard(true);
            else if(!standbyPaused && Headset.granted(this))HeadsetStandby.connect(this,false);
        }
        boolean linked=active?Mic.usingHeadset && Mic.capturing:HeadsetStandby.ready();
        refreshConnection();
        int badge=!headsetSelected?0:linked?1:HeadsetStandby.busy()?2:3;
        if(lastBadge!=badge){
            lastBadge=badge;
            paintChoice(boardChoice,headsetSelected);
            paintChoice(phoneChoice,!headsetSelected);
            boardChoice.setText(badge==1?"● 耳麦":badge==2?"耳麦…":"耳麦");
            boardChoice.setContentDescription(badge==1?"耳麦，已连接":badge==2?"耳麦，连接中":"耳麦，未连接");
        }
    }

    private void updateListenTitle() {
        lastButton=-1;
        renderButton();
    }

    private void renderButton() {
        boolean active=Mic.active;
        int state=setup.running?5:active?(Mic.capturing && !Mic.reconnecting?2:1):
                  startingUntil>SystemClock.elapsedRealtime()?1:
                  headsetSelected && !HeadsetStandby.ready()?(HeadsetStandby.busy()?3:4):0;
        if(state==lastButton)return;
        lastButton=state;
        active=state==1 || state==2;
        String selected=selectedMode();
        String suffix=selected.isEmpty()?"":" · "+Mode.valueOf(selected).title;
        String ink=active?"#FFB9C8":DARK;
        listen.setTextColor(Color.parseColor(ink));
        listen.setBackground(surface(active?"#EA40232F":"#EFC4B6FF",48));
        if(state==1){meter.loading();return;}
        if(state==5){meter.listening(false,"停止测试");return;}
        if(state==3 || state==4){
            meter.listening(false,state==3?"正在连接耳麦…":"连接耳麦");
            return;
        }
        if(active){
            // Keep the stop action available to screen readers without drawing text.
            meter.listening(true,"停止聆听"+suffix);
            return;
        }
        SpannableString title=new SpannableString("   开始聆听"+suffix);
        android.graphics.drawable.Drawable glyph=icon("mic",ink);
        glyph.setBounds(0,0,dp(21),dp(21));
        title.setSpan(new android.text.style.ImageSpan(glyph),0,1,Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        meter.listening(false,title);
    }

    private void restoreConnection() {
        prompt("retry","恢复默认连接？")
            .setMessage("移除扫码保存的中转地址，改用应用自带的连接方式。电脑配对和聊天记录都会保留。")
            .setNegativeButton("取消",null).setPositiveButton("恢复",(x,w)->{
                Peer.restoreDefault(this);
                toast("已恢复默认连接");
                connected=checked=false;
                updateVersion=updateManifest=route=issue="";
                check();
            }).show();
    }

    private void startSelected(Mode option) {
        String mode=option.protocol;
        String consentKey="notice57."+mode;
        if(!headsetSelected && choices.getBoolean(consentKey,false)) {permit(mode);return;}
        String message;
        if(option==Mode.TEMP) {
            message=audioNotice()+"本轮不保存录音，文字仅在前台临时显示，最多 10 分钟。";
        } else {
            message="请先征得在场的人同意。声音只传到电脑，"+(option==Mode.SOUND?"不保存，最多 10 分钟。":"加密保存，断网时手机暂存后补传，最长 24 小时。");
        }
        if(headsetSelected)message="本次使用蓝牙耳麦板。"+message;
        prompt(option.icon,option.title).setMessage(message).setNegativeButton("取消",null)
            .setPositiveButton("同意并开始",(x,w)->{
                if(!ready() || !Assistant.unlocked(this) || !option.name().equals(selectedMode()))return;
                choices.edit().putBoolean(consentKey,true).apply();
                permit(mode);
            }).show();
    }

    private void clearHistory() {
        prompt("trash","清除手机对话记录？")
            .setMessage("电脑上的加密记录和单独保存的记忆会保留。")
            .setNegativeButton("取消",null).setPositiveButton("清除",(d,w)->{savedFirst=-1;historyLimit=SpeechLog.INITIAL;Mic.previews.clear();SpeechLog.clear(this);}).show();
    }

    private String audioNotice() {
        return "请先征得在场的人同意。开启后，即使没叫我，含背景声的有声片段也会交给 DeepSeek 处理，按用量计费。询问实时信息或要求联网时，公开搜索词或链接会交给 DeepSeek 搜索，另行计费。可在齿轮里选择仅查记忆。追问会带上最近 6 轮对话。手机解锁时可能读出私密内容。安静时只发状态，开口时会带上前一小段声音。";
    }

    @Override protected void onActivityResult(int request,int result,Intent data){
        super.onActivityResult(request,result,data);
        if(request==81 && result==RESULT_OK && data!=null && !Mic.active){
            boolean board=data.getBooleanExtra("headset",false);
            closeSettings();
            column.post(()->{if(resumed)(board?boardChoice:phoneChoice).performClick();});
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
        if(setup.running){setup.stop();return;}
        if (Mic.active) { stopService(new Intent(this,Mic.class)); return; }
        if(startingUntil>SystemClock.elapsedRealtime())return;
        if(headsetSelected && !HeadsetStandby.ready()){connectBoard(true);return;}
        if (!ready()) return;
        Assistant.clear();
        String selected=selectedMode();
        if(!selected.isEmpty()){startSelected(Mode.valueOf(selected));return;}
        if(choices.getBoolean("full57",false)){permit(defaultMode());return;}
        prompt("mic","开始聆听？")
            .setMessage("请先征得在场人的同意。离开页面仍会收音，拔耳机不保证停止，再次点击底部波纹即可停止聆听。\n\n包括未唤醒时的有声片段也会交给 DeepSeek 转写、筛选记忆和整理，按量计费。联网查询会发送搜索词或链接，可能另计费。\n\n手机保留聊天和记忆，电脑加密保存录音和文字。新录音和转写会自动加密备份到配置的华为云 OBS，可能产生费用。断线期间仅补存录音，停止后继续处理已排队内容。")
            .setNegativeButton("取消",null).setPositiveButton("同意并开始",(x,w)->{
                if(!ready() || !Assistant.unlocked(this) || !selectedMode().isEmpty())return;
                choices.edit().putBoolean("full57",true).apply();
                permit(defaultMode());
            }).show();
    }

    private String defaultMode() { return "assist-full/3"; }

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
            updateManifest=r.updateManifest;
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
                loadHistory();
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
            update(status,active?"":!updateVersion.isEmpty()?"更新至 "+updateVersion:
                online || checking?"":"未连接");
            status.setVisibility(status.length()>0?View.VISIBLE:View.GONE);
            status.setTextColor(Color.parseColor(!active && !updateVersion.isEmpty()?ACCENT:MUTED));
            if(unlocked)updatePreviews(now);
            deviceState(now,active);
            setup.tick(unlocked,active);
            renderButton();
            meter.tick(unlocked?Mic.waveLevel(now):0);
            renderHistory(unlocked,active);
            edge.awake(unlocked && active && !Mic.reconnecting && (Mic.inChat || Mic.speaking));
            Assistant.UI.postDelayed(this,active?110:350);
        }
    };

    @Override protected void onResume() {
        super.onResume();
        resumed=true;
        Assistant.UI.removeCallbacks(expireStandby);
        IntentFilter calendar=new IntentFilter(Intent.ACTION_DATE_CHANGED);
        calendar.addAction(Intent.ACTION_TIME_CHANGED);
        calendar.addAction(Intent.ACTION_TIMEZONE_CHANGED);
        registerReceiver(calendarChanged,calendar);
        Assistant.retryReceipts(getApplicationContext());
        FollowUp.sync(this);
        Assistant.visible=true;
        Journey.page=this;
        Conditions.resume(this);
        if(!returningFromSource && (settings==null || !settings.showing())) savedFirst=-1;
        else if(savedFirst>=0)historyLimit=savedLimit;
        returningFromSource=false;
        nextCheck=0;
        updateListenTitle();
        setup.resume();
        refresh.run();
    }

    @Override protected void onPause() {
        resumed=false;
        setup.pause();
        Assistant.UI.postDelayed(expireStandby,60000);
        unregisterReceiver(calendarChanged);
        // Only retain a numeric viewport while navigating from Settings.
        if((returningFromSource || settings!=null && settings.showing()) && displayed>=0 && Assistant.unlocked(this)) {
            savedFirst=-1;
            if(history.getChildCount()>0 && history.getLastVisiblePosition()<lines.getCount()-1) {
                savedFirst=history.getFirstVisiblePosition();
                savedTop=history.getChildAt(0).getTop()-history.getPaddingTop();
                savedLimit=historyLimit;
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
        shown=null;
        actions.setVisibility(View.GONE);
        super.onPause();
    }

    @Override protected void onDestroy() {
        if(switchPrompt!=null)switchPrompt.dismiss();
        Assistant.UI.removeCallbacks(expireStandby);
        dismissConnection();
        if(!isChangingConfigurations() && !Mic.active)HeadsetStandby.release();
        closeSettings();
        super.onDestroy();
    }

    private void permit(String mode) {
        if (Mic.active) return;
        pendingMode=mode;
        pendingHeadset=headsetSelected;
        if(pendingHeadset){
            if(!Headset.granted(this) || !HeadsetStandby.ready()){connectBoard(true);return;}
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
        if(code==82){
            setup.permission(results.length>0 && results[0]==PackageManager.PERMISSION_GRANTED);
            return;
        }
        if(code==81){
            askedPermission=false;
            if(Headset.granted(this) && Boolean.TRUE.equals(switching))requestBoard=true;
            else {cancelSwitch();toast("未授权蓝牙，可点耳麦重试或选择手机");}
            return;
        }
        if (code!=80 || results.length==0) return;
        for (int r:results) if (r!=PackageManager.PERMISSION_GRANTED) {
            Toast.makeText(this,"需要麦克风和通知权限，方便随时停止",Toast.LENGTH_LONG).show(); return;
        }
        begin();
    }
    private boolean testing(){
        if(!setup.running)return false;
        toast("请先停止收音测试");return true;
    }
    void refreshName(){lines.notifyDataSetChanged();}
    boolean boardMode(){return headsetSelected;}
    boolean testReady(){
        if(!resumed || Mic.active || switching!=null || startingUntil>SystemClock.elapsedRealtime()
                || !Assistant.unlocked(this))return false;
        if(headsetSelected && !HeadsetStandby.ready()){connectBoard(true);return false;}
        return true;
    }
    void afterTest(){
        if(headsetSelected){
            lastBadge=-1;
            reconnectAfter=SystemClock.elapsedRealtime()+1200;
        }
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
        if(pendingHeadset!=headsetSelected)return;
        if(pendingHeadset && !HeadsetStandby.ready()){connectBoard(true);return;}
        Intent i=new Intent(this,Mic.class)
            .putExtra("mode",pendingMode).putExtra("headset",pendingHeadset);
        pendingMode=null;
        try { startForegroundService(i); setup.fold(false); closeSettings(); startingUntil=SystemClock.elapsedRealtime()+5000; renderButton(); }
        catch (IllegalStateException | SecurityException e) {
            Toast.makeText(this, "启动失败，请在前台确认权限后重试", Toast.LENGTH_LONG).show();
        }
    }
}
