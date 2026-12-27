package top.xinmatrix.secretarylab;

import android.Manifest;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.*;
import java.io.*;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import javax.net.ssl.SSLSocket;

/** Explicit foreground enrollment. No files, archive queue, or cloud ASR. */
public final class MyVoice extends LocalPage {
    private static final String[] LINES={
        "早上好，今天的天气不错，我想出去散散步。",
        "下午有个会议，我会提前十分钟到达会议室。",
        "周末去公园看看，回家路上再买一些水果。"
    };
    private TextView state, phrase, help;
    private Button action, forget;
    private ProgressBar progress, volume;
    private volatile int ticket;
    private volatile Socket connection;
    private boolean registered, busy;

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        label(column,"我的声纹",26);
        LinearLayout box=card("","");
        state=label(box,"正在连接电脑…",16);
        state.setTextColor(Color.parseColor(ACCENT));
        state.setGravity(Gravity.CENTER);
        phrase=label(box,LINES[0],21);
        phrase.setGravity(Gravity.CENTER);
        phrase.setMinHeight(dp(104));
        progress=bar(box,180);
        volume=bar(box,100);
        help=label(box,"",14);
        help.setGravity(Gravity.CENTER);
        action=button(column,"开始录入",v->{
            if(busy) {cancel();refresh();return;}
            if(checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED){
                requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO},61);
                return;
            }
            if(Mic.active) {state.setText("请先停止聆听");return;}
            if(registered)prompt("mic","重新录入声纹？")
                .setMessage("新登记成功后会清除学习样本和发言者档案，聊天原话保留。")
                .setNegativeButton("取消",null).setPositiveButton("重新录入",(d,w)->start()).show();
            else start();
        });
        tint(action,ACCENT,DARK);
        forget=button(column,"删除我的声纹",v->prompt("trash","删除我的声纹？")
            .setMessage("将清除本人登记、学习样本和发言者档案。保留原有聊天记录。")
            .setNegativeButton("取消",null).setPositiveButton("删除",(d,i)->request("forget",null)).show());
        tint(forget,SOFT,"#FFB9C8");
        label(column,"请本人在安静处使用手机麦克风。三句自动切换，每句 6 秒。录音只传到配对电脑，提取特征后不保留登记录音。",14);
        label(column,"完整聆听会在电脑本地学习清晰的声音。发言人名字为金色表示已学习，点开原话可撤回。请在他人同意后使用。声纹不能用于身份验证。",14);
    }

    private ProgressBar bar(LinearLayout box,int max){
        ProgressBar p=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        p.setMax(max);
        p.setProgressTintList(android.content.res.ColorStateList.valueOf(Color.parseColor(ACCENT)));
        box.addView(p,-1,dp(14));
        return p;
    }

    @Override protected void onResume(){super.onResume();refresh();}
    @Override protected void onPause(){cancel();super.onPause();}

    private void cancel(){
        ticket++;
        busy=false;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        Socket s=connection;
        connection=null;
        if(s!=null)new Thread(()->{try{s.close();}catch(IOException ignored){}}).start();
    }

    private void refresh(){request("status",null);}

    private void finishState(String reply,String op){
        busy=false;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        volume.setVisibility(View.GONE);
        progress.setVisibility(View.GONE);
        if(reply.equals("SET") || reply.equals("EMPTY")) registered=reply.equals("SET");
        if(("SET".equals(reply) && "enroll".equals(op)) || "EMPTY".equals(reply))SpeakerBook.clear(this);
        forget.setVisibility(registered?View.VISIBLE:View.GONE);
        boolean ok=reply.equals("SET") || reply.equals("EMPTY") || reply.equals("RETRY");
        state.setText(reply.equals("RETRY")?"没听清三句一致的声音，请重录":
            reply.equals("BUSY")?"请先停止聆听，再试一次":
            reply.equals("MIC")?"麦克风不可用，请检查权限":
            !ok?"暂时连不上声纹服务，请检查电脑":
            registered?(op.equals("enroll")?"录入成功":"已录入"):"尚未录入");
        phrase.setText(registered?"已保存你的声音特征":LINES[0]);
        help.setText(registered?"开始聆听后，在聊天中查看说话人":"先看第一句，点开始后朗读");
        action.setEnabled(true);
        action.setText(!ok && !reply.equals("MIC")?"重新连接":registered?"重新录入":"开始录入");
        if(!ok && !reply.equals("MIC")) action.setTag("retry"); else action.setTag(null);
    }

    private void start(){
        if(action.getTag()!=null){refresh();return;}
        busy=true;
        int id=++ticket;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        action.setText("取消录入");
        forget.setVisibility(View.GONE);
        state.setText("正在准备手机麦克风…");
        phrase.setText(LINES[0]);
        progress.setProgress(0);
        progress.setVisibility(View.VISIBLE);
        volume.setVisibility(View.VISIBLE);
        help.setText("看到倒计时再开始读");
        new Thread(()->record(id),"voice-enrollment").start();
    }

    private void record(int id){
        byte[] data=new byte[180*3200];
        AudioRecord mic=null;
        boolean done=false;
        try {
            int channel=AudioFormat.CHANNEL_IN_MONO, encoding=AudioFormat.ENCODING_PCM_16BIT;
            int min=AudioRecord.getMinBufferSize(16000,channel,encoding);
            if(min<=0 || Mic.active || id!=ticket)throw new IOException();
            mic=new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION,16000,channel,encoding,Math.max(min*2,16000));
            if(id!=ticket)return;
            mic.startRecording();
            if(mic.getRecordingState()!=AudioRecord.RECORDSTATE_RECORDING)throw new IOException();
            for(int n=0;n<180 && id==ticket;n++){
                final int i=n;
                if(n%60==0)runOnUiThread(()->{if(ticket==id)phrase.setText(LINES[i/60]);});
                int bytes=mic.read(data,n*3200,3200,AudioRecord.READ_BLOCKING);
                if(bytes!=3200)throw new IOException();
                final int level=SpeechGate.level(data,n*3200);
                runOnUiThread(()->{
                    if(id!=ticket)return;
                    state.setText("第 "+(1+i/60)+" / 3 句    ·    "+(6-i%60/10)+" 秒");
                    progress.setProgress(i+1);
                    volume.setProgress(level);
                    help.setText(level>5?"正在收音":"请靠近麦克风朗读");
                });
            }
            done=id==ticket;
        }catch(Exception ignored){
            runOnUiThread(()->{if(id==ticket)finishState("MIC","enroll");});
        }finally{
            if(mic!=null)mic.release();
            if(!done)Arrays.fill(data,(byte)0);
        }
        if(done)runOnUiThread(()->{
            if(id==ticket)request("enroll",data);
            else Arrays.fill(data,(byte)0);
        });
    }

    private void request(String op,byte[] data){
        int id=++ticket;
        busy=false;
        action.setEnabled(false);
        forget.setVisibility(View.GONE);
        if(data!=null){
            state.setText("正在电脑上核对三段声音…");
            help.setText("已停止收音");
            volume.setVisibility(View.GONE);
        }
        new Thread(()->{
            String result="ERROR";
            try(SSLSocket socket=Peer.connect(this,s->{if(id==ticket)connection=s;})){
                if(id!=ticket)return;
                socket.setSoTimeout(60000);
                OutputStream out=socket.getOutputStream();
                BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.US_ASCII));
                result=Peer.authenticate(in,out,"speaker-"+op+"/1");
                if(data!=null && "READY".equals(result) && id==ticket){
                    out.write(data);
                    out.flush();
                    result=in.readLine();
                }
            }catch(Exception ignored){result="ERROR";}
            finally{
                if(data!=null)Arrays.fill(data,(byte)0);
                if(ticket==id)connection=null;
            }
            String reply=result==null?"ERROR":result;
            runOnUiThread(()->{if(id==ticket)finishState(reply,op);});
        },"voice-profile").start();
    }
}
