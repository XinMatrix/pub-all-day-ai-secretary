package top.xinmatrix.secretarylab;

import android.Manifest;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.media.*;
import android.text.InputFilter;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import javax.net.ssl.SSLSocket;
import org.json.*;
import static top.xinmatrix.secretarylab.LocalPage.*;

/** Inline first-use card. No audio source is opened until an explicit tap. */
final class InitialSetup extends ScrollView {
    private final Main host;
    private final SharedPreferences prefs;
    private final EditText name;
    private final TextView voice,info,save,record,run,done,caption;
    private final ProgressBar bar;
    private boolean shown,awaiting,passed,saving,enrolled;
    private final Runnable autoFold=this::complete;
    private int profileTicket;
    String nickname="";
    boolean running;
    private volatile boolean cancelled;
    private volatile LiveHeadset device;
    private volatile Socket socket;
    private final Runnable timeout=()->{if(running)stop();};
    private static final String PREFIX="用户希望被称呼为「";
    InitialSetup(Main page,SharedPreferences choices){
        super(page);
        host=page;prefs=choices;
        setVerticalScrollBarEnabled(false);
        setBackground(page.surface(PANEL,22));
        setVisibility(GONE);
        LinearLayout box=new LinearLayout(page);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(16),dp(10),dp(16),dp(14));
        addView(box,-1,-2);
        LinearLayout title=row(box);
        text(title,"初始设置",21);
        done=action(title,"稍后",false,v->{
            if(running){stop();return;}
            if(saving){message("正在保存称呼");return;}
            if(!value().equals(nickname) && !value().isEmpty()){message("请先保存称呼");return;}
            fold(true);
        });
        page.label(box,"怎么称呼你？",16);
        LinearLayout person=row(box);
        name=new EditText(page);
        page.inputStyle(name);
        name.setHint("输入称呼");
        name.setPadding(dp(12),0,dp(10),0);
        name.setSingleLine();
        name.setSaveEnabled(false);
        name.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_DONE);
        name.setFilters(new InputFilter[]{new InputFilter.LengthFilter(20)});
        person.addView(name,new LinearLayout.LayoutParams(0,dp(44),1));
        save=action(person,"保存",false,v->saveName());
        page.label(box,"保存后记入手机和配对电脑的记忆",13);
        divider(box);
        LinearLayout audio=row(box);
        LinearLayout details=stack(audio);
        page.label(details,"我的声纹",16);
        voice=page.label(details,"用手机麦克风录入",13);
        record=action(audio,"录入",false,v->{if(!running)host.open(MyVoice.class);});
        divider(box);
        LinearLayout test=row(box);
        caption=text(test,"收音与连接",16);
        run=action(test,"测试",true,v->{if(running)stop();else test();});
        bar=new ProgressBar(page,null,android.R.attr.progressBarStyleHorizontal);
        bar.setMax(60);
        bar.setProgressTintList(android.content.res.ColorStateList.valueOf(Color.parseColor(ACCENT)));
        box.addView(bar,-1,dp(12));
        info=page.label(box,"点测试后说一句话，5 秒结束，不保存",14);
        info.setMinHeight(dp(36));
        shown=!prefs.getBoolean("initialFolded",false) && !Mic.active;
    }
    private int dp(int n){return host.dp(n);}
    private void message(String s){Toast.makeText(host,s,Toast.LENGTH_SHORT).show();}
    @Override protected void onMeasure(int w,int h){
        int cap=Math.min(MeasureSpec.getSize(h),getResources().getDisplayMetrics().heightPixels*55/100);
        super.onMeasure(w,MeasureSpec.makeMeasureSpec(cap,MeasureSpec.AT_MOST));
    }
    private LinearLayout row(LinearLayout box){
        LinearLayout r=new LinearLayout(host);r.setGravity(Gravity.CENTER_VERTICAL);
        box.addView(r,-1,-2);return r;
    }
    private LinearLayout stack(LinearLayout box){
        LinearLayout s=new LinearLayout(host);s.setOrientation(LinearLayout.VERTICAL);
        box.addView(s,new LinearLayout.LayoutParams(0,-2,1));return s;
    }
    private TextView text(LinearLayout row,String title,int size){
        TextView t=host.label(row,title,size);
        t.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));return t;
    }
    private void divider(LinearLayout box){
        View line=new View(host);line.setBackgroundColor(Color.parseColor(SOFT));
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,dp(1));
        p.topMargin=p.bottomMargin=dp(8);box.addView(line,p);
    }
    private TextView action(LinearLayout row,String title,boolean filled,OnClickListener click){
        TextView t=host.label(row,title,15);
        t.setPadding(dp(12),0,dp(12),0);
        t.setGravity(Gravity.CENTER);
        t.setTextColor(Color.parseColor(filled?DARK:ACCENT));
        t.setBackground(host.surface(filled?ACCENT:SOFT,18));
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-2,dp(42));
        p.leftMargin=dp(8);t.setLayoutParams(p);
        t.setMinWidth(dp(66));t.setOnClickListener(click);t.setFocusable(true);
        return t;
    }
    void display(){
        shown=true;scrollTo(0,0);
        tick(Assistant.unlocked(host),Mic.active);refreshProfile();
    }
    void fold(boolean remember){
        if(!shown)return;
        removeCallbacks(autoFold);
        shown=false;profileTicket++;setVisibility(GONE);
        name.clearFocus();
        host.getSystemService(android.view.inputmethod.InputMethodManager.class).hideSoftInputFromWindow(getWindowToken(),0);
        if(remember)prefs.edit().putBoolean("initialFolded",true).apply();
    }
    void tick(boolean unlocked,boolean active){
        if(running && (!unlocked || active))stop();
        boolean visible=shown && unlocked && !active;
        if(visible!=(getVisibility()==VISIBLE))setVisibility(visible?VISIBLE:GONE);
        if(visible){
            String text=host.boardMode()?"耳麦收音与连接":"手机收音与连接";
            if(!text.contentEquals(caption.getText()))caption.setText(text);
        }
    }
    private void complete(){
        if(shown && passed && enrolled && !nickname.isEmpty() && nickname.equals(value())
                && !running && !saving && !name.hasFocus())fold(true);
    }
    void changedDevice(){
        removeCallbacks(autoFold);
        passed=false;bar.setProgress(0);done.setText("稍后");
        info.setText("点测试后说一句话，5 秒结束，不保存");
    }
    void pause(){profileTicket++;removeCallbacks(autoFold);if(running)stop();setVisibility(GONE);}
    void resume(){
        if(!saving)loadName();
        if(shown && !Mic.active)refreshProfile();
        if(awaiting){awaiting=false;post(()->{if(shown && !host.boardMode())test();});}
    }
    void permission(boolean ok){
        if(!ok){info.setText("需要允许麦克风权限，再点测试");return;}
        awaiting=true;
        post(()->{if(awaiting && shown && !host.boardMode() && host.hasWindowFocus()){awaiting=false;test();}});
    }
    private void refreshProfile(){
        int id=++profileTicket;
        new Thread(()->{
            String state="";
            try(SSLSocket s=Peer.connect(host,t->{})){
                s.setSoTimeout(6000);
                state=Peer.authenticate(new BufferedReader(new InputStreamReader(s.getInputStream(),
                        StandardCharsets.US_ASCII)),s.getOutputStream(),"speaker-status/1");
            }catch(Exception ignored){}
            boolean enrolled="SET".equals(state),empty="EMPTY".equals(state);
            host.runOnUiThread(()->{
                if(id!=profileTicket || !shown || host.isDestroyed())return;
                this.enrolled=enrolled;
                voice.setText(enrolled?"已录入 · 无需重录":empty?"用手机麦克风录入":"暂未确认录入状态");
                record.setText(enrolled?"查看":empty?"录入":"检查");
            });
        },"setup-voice-status").start();
    }
    private String value(){return name.getText().toString().trim();}
    private int find(JSONArray all){
        String id=prefs.getString("nicknameId","");
        for(int i=0;i<all.length();i++){
            JSONObject o=all.optJSONObject(i);
            if(o!=null && !id.isEmpty() && id.equals(o.optString("id")) &&
               "manual".equals(o.optString("source")) && o.optString("text").startsWith(PREFIX)
               && o.optString("text").endsWith("」。"))return i;
        }
        return -1;
    }
    private void loadName(){
        NoteStore.IO.execute(()->{
            try{
                JSONArray all=new NoteStore(host).load();int i=find(all);
                String raw=i<0?"":all.getJSONObject(i).getString("text");
                String next=i<0?"":raw.substring(PREFIX.length(),raw.length()-2);
                host.runOnUiThread(()->{
                    if(host.isDestroyed() || saving)return;
                    if(value().equals(nickname))name.setText(next);
                    nickname=next;host.refreshName();
                });
            }catch(Exception ignored){}
        });
    }
    private void saveName(){
        String selected=value();
        if(saving || running || !Assistant.unlocked(host))return;
        if(selected.isEmpty() || selected.matches(".*[「」\\p{Cntrl}].*")){
            message("请输入简短的称呼");return;
        }
        saving=true;save.setText("保存中");name.setEnabled(false);
        NoteStore.IO.execute(()->{
            boolean local=false;String status="手机保存失败，请重试";
            try{
                NoteStore store=new NoteStore(host);
                JSONArray all=store.identified();int i=find(all);
                if(i<0 && all.length()>=NoteStore.LIMIT)throw new IOException();
                JSONObject old=i<0?null:all.getJSONObject(i);
                String body=PREFIX+selected+"」。";
                JSONObject item=old;
                if(old==null || !body.equals(old.optString("text"))){
                    item=new JSONObject().put("text",body).put("source","manual")
                        .put("id",old==null?NoteStore.newId():old.getString("id"))
                        .put("revision",old==null?1:old.getInt("revision")+1)
                        .put("confirmed",System.currentTimeMillis());
                    all.put(i<0?all.length():i,item);store.save(all);
                    prefs.edit().putString("nicknameId",item.getString("id")).apply();
                }
                local=true;status="已存手机，电脑未确认，可再点保存";
                if(Assistant.unlocked(host))status="已存手机 · "+Sync.transfer(host,item);
            }catch(Exception ignored){}
            boolean stored=local;String result=status;
            host.runOnUiThread(()->{
                if(host.isDestroyed())return;
                saving=false;save.setText("保存");name.setEnabled(!running);
                if(stored){nickname=selected;host.refreshName();name.clearFocus();}
                if(shown && Assistant.visible && Assistant.unlocked(host))message(result);
            });
        });
    }
    private void test(){
        if(running || saving || !host.testReady())return;
        removeCallbacks(autoFold);
        boolean board=host.boardMode();
        if(!board && host.checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED){
            host.requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO},82);return;
        }
        HeadsetStandby.Link link=board?HeadsetStandby.take():null;
        if(board && link==null){info.setText("耳麦已断开，请重新连接");return;}
        if(link!=null)device=new LiveHeadset(host.getApplicationContext(),link);
        running=true;cancelled=false;passed=false;
        name.setEnabled(false);record.setEnabled(false);save.setEnabled(false);
        run.setText("停止");done.setVisibility(INVISIBLE);
        info.setText("正在连接，请稍候…");bar.setProgress(0);
        postDelayed(timeout,18000);
        new Thread(()->measure(board),"setup-input").start();
    }
    void stop(){
        if(cancelled)return;
        cancelled=true;run.setEnabled(false);run.setText("停止中");
        Socket current=socket;LiveHeadset audio=device;
        new Thread(()->{
            if(audio!=null)audio.close();
            if(current!=null)try{current.close();}catch(IOException ignored){}
        },"setup-stop").start();
    }
    private void check()throws IOException{if(cancelled)throw new IOException();}
    private void measure(boolean board){
        AudioRecord phone=null;
        LiveHeadset headset=device;
        byte[] data=new byte[3200];
        String result="电脑未连通，请检查网络后重试";
        boolean ok=false;
        try(SSLSocket s=Peer.connect(host,t->socket=t)){
            check();s.setSoTimeout(6000);
            OutputStream out=s.getOutputStream();
            String reply=Peer.authenticate(new BufferedReader(new InputStreamReader(s.getInputStream(),
                    StandardCharsets.US_ASCII)),out,"quiet1/local");
            if(!"OK".equals(reply))throw new IOException();
            check();
            result=board?"耳麦没有传回声音，请重新连接":"手机麦克风不可用，请检查权限";
            if(board){
                headset.connect();check();headset.start();
            }else{
                int min=AudioRecord.getMinBufferSize(16000,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT);
                phone=new AudioRecord(MediaRecorder.AudioSource.MIC,16000,AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,Math.max(16000,2*min));
                check();phone.startRecording();
                if(phone.getRecordingState()!=AudioRecord.RECORDSTATE_RECORDING)throw new IOException();
            }
            int[] levels=new int[50];
            int clipped=0;
            for(int j=0;j<50;j++){
                check();
                if(board)headset.read(data,false);
                else if(phone.read(data,0,data.length,AudioRecord.READ_BLOCKING)!=data.length)throw new IOException();
                check();
                // Reserve the non-archiving audio session for USB authorization.
                // Only send a duration marker, never the microphone samples.
                out.write(0);out.write(1);out.flush();
                long sum=0;
                for(int k=0;k<data.length;k+=2){
                    int x=(data[k]&255)+(data[k+1]<<8);
                    sum+=(long)x*x;
                    if(Math.abs(x)>=32500)clipped++;
                }
                int db=(int)Math.round(10*Math.log10(Math.max(1,sum/1600.0)/1073741824.0));
                levels[j]=db;
                int seconds=5-j/10;
                host.runOnUiThread(()->{
                    if(cancelled || !running)return;
                    bar.setProgress(Math.max(0,60+db));
                    info.setText("已连通 · 请说话  "+seconds+" 秒    "+db+" dBFS");
                });
            }
            Arrays.sort(levels);
            int db=levels[46];
            String grade=clipped>15 || db>=-6?"过响，请拉远一点":db<-55?"没听清，请再说一句":
                    db<-38?"偏轻，请靠近麦克风":db-levels[6]<5?"声音变化小，请停顿再说":"音量合适";
            ok=clipped<=15 && db>=-38 && db< -6 && db-levels[6]>=5;
            result="已连通 · "+db+" dBFS · "+grade;
        }catch(Exception | LinkageError ignored){}
        finally{
            if(phone!=null)phone.release();
            if(headset!=null)headset.close();
            socket=null;device=null;
            Arrays.fill(data,(byte)0);
            String hint=result;boolean success=ok;
            host.runOnUiThread(()->{
                removeCallbacks(timeout);running=false;
                if(host.isDestroyed())return;
                host.afterTest();passed=success && !cancelled;
                done.setVisibility(VISIBLE);done.setText(passed?"完成":"稍后");
                name.setEnabled(true);record.setEnabled(true);save.setEnabled(true);
                run.setEnabled(true);run.setText("重测");bar.setProgress(0);
                info.setText(cancelled?"测试已停止":hint);
                if(passed)postDelayed(autoFold,3500);
            });
        }
    }
}
