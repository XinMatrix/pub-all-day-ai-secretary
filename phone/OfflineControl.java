package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.media.*;
import android.os.*;
import android.widget.TextView;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.regex.*;
import java.util.concurrent.*;
import org.json.*;

/** Short, opt-in local speech. Only operates on an already sounding occurrence. */
public final class OfflineControl extends Activity {
    private static final ExecutorService CPU=Executors.newSingleThreadExecutor();
    private static native byte[] decode(String folder,byte[] pcm);
    static synchronized String recognize(Context c,byte[] pcm)throws IOException{
        System.loadLibrary("gate80");
        File root=new File(c.getCodeCacheDir(),"local52");
        if(!root.isDirectory() && !root.mkdirs())throw new IOException();
        for(String name:new String[]{"model.int8.onnx","tokens.txt"}){
            File f=new File(root,name);
            try(InputStream in=c.getAssets().open("asr/"+name)){
                if(f.length()!=in.available() || f.length()==0){
                    try(FileOutputStream out=new FileOutputStream(f)){
                        byte[] buffer=new byte[65536];
                        int n;while((n=in.read(buffer))!=-1)out.write(buffer,0,n);
                    }
                }
            }
        }
        byte[] text=decode(root.getPath(),pcm);
        if(text==null)throw new IOException();
        return new String(text,StandardCharsets.UTF_8).replaceAll("[\\s\\p{P}]","");
    }
    // A character n-gram nearest-neighbour classifier with an explicit rejection class.
    private static final String[] OPS={"ack","snooze","cancel","reject"};
    private static final String[] TRAIN={
        "知道啦 收到了 好的明白 听到了 确认收到 知晓 已经听见 清楚了 提醒已收到 确认本次 知道了 我听见了 已知悉",
        "稍后提醒 推后 延后 推迟 延迟 等会再响 过一会再叫 稍等 晚点喊 再等一会 延时 再提醒我 延期 往后挪",
        "取消提醒 撤消闹钟 取消闹铃 删掉闹钟 取消掉 撤销这个提醒 关闭闹钟 关掉闹铃 终止提醒 取消重复 取消闹钟",
        "不知道 还没收到 别取消 不要取消 不要推迟 别关掉 没听见 不能取消 怎么取消 什么时间 为什么取消 可不可以 不确认 别延后 我没明白 不想取消 什么提醒 新设提醒 天气如何"
    };
    static Set<String> features(String s){
        Set<String> v=new HashSet<>();
        for(int k=1;k<=3;k++)for(int i=0;i+k<=s.length();i++)v.add(s.substring(i,i+k));
        return v;
    }
    private static final Pattern TIME=Pattern.compile("([0-9]{1,4}|[零一二两三四五六七八九十百半]+)(分钟|分|秒钟|秒|小时|钟头)");
    static int number(String s){
        if(s.matches("[0-9]+"))return Integer.parseInt(s);
        int sum=0,n=0;
        for(char ch:s.replace('两','二').toCharArray()){
            if(ch=='十'||ch=='百'){sum+=Math.max(1,n)*(ch=='十'?10:100);n=0;}
            else n="零一二三四五六七八九".indexOf(ch);
        }
        return sum+n;
    }
    static JSONObject intent(String text,long stamp)throws Exception{
        if(text.isEmpty() || text.length()>38 || text.matches(".*[不没别勿否吗么谁何未].*"))return null;
        Matcher m=TIME.matcher(text);
        int seconds=0,end=0;
        while(m.find()){
            if(end!=0 && end!=m.start())return null;
            end=m.end();
            int factor=m.group(2).matches("小时|钟头")?3600:m.group(2).startsWith("分")?60:1;
            seconds+=m.group(1).equals("半")?factor/2:number(m.group(1))*factor;
        }
        if(seconds>86400)return null;
        String plain=TIME.matcher(text).replaceAll("");
        Set<String> v=features(plain);
        double[] score=new double[OPS.length];
        for(int i=0;i<OPS.length;i++)for(String sample:TRAIN[i].split(" ")){
            Set<String> u=features(sample);
            int total=u.size();u.retainAll(v);
            if(u.size()>=3)score[i]=Math.max(score[i],u.size()/(double)total*Math.sqrt(Math.min(1,total/6.0)));
        }
        int best=0;
        for(int i=1;i<score.length;i++)if(score[i]>score[best])best=i;
        if(best==3 || score[best]<.34 || (best==1)!=(seconds>0))return null;
        for(int i=0;i<score.length;i++)if(i!=best && score[best]-score[i]<.1)return null;
        JSONObject t=new JSONObject().put("action","alarm_control").put("op",OPS[best]).put("requested",stamp);
        if(seconds>0)t.put("seconds",seconds);
        return t;
    }

    static String handle(Context c,byte[] pcm,long stamp,String id,long fired){
        try{
            JSONObject task=intent(recognize(c,pcm),stamp);
            if(task!=null){
                synchronized(Reminder.class){
                    if(id!=null && (fired==0 || Reminder.active(c,id)!=fired))return "原提醒已处理。";
                    return Reminder.control(c,task);
                }
            }
        }catch(Exception | LinkageError ignored){}
        return "离线没有听清，未更改提醒。";
    }
    static PendingIntent open(Context c,String id,long at){
        return PendingIntent.getActivity(c,0,new Intent(c,OfflineControl.class)
            .setData(android.net.Uri.parse("secretary:local/"+id+"/"+at)).putExtra("id",id).putExtra("at",at),
            PendingIntent.FLAG_IMMUTABLE);
    }
    private volatile boolean stopped;
    private TextView info;
    @Override public void onCreate(Bundle b){
        super.onCreate(b);
        info=new TextView(this);info.setTextSize(23);info.setPadding(46,120,46,0);setContentView(info);
        String id=getIntent().getStringExtra("id");
        long at=getIntent().getLongExtra("at",0);
        if(!Assistant.unlocked(this) || id==null || at==0 || Reminder.active(this,id)!=at
                || !Preflight.granted(this,android.Manifest.permission.RECORD_AUDIO)
                || Mic.active && !Mic.usingHeadset){
            info.setText("请解锁并允许麦克风，仅在手机麦克风空闲且提醒有效时使用。");return;
        }
        info.setText("手机离线语音 · 请说确认、推迟时长或取消。仅在此页收音六秒。");
        CPU.execute(()->{
            AudioRecord a=null;
            try{
                int min=AudioRecord.getMinBufferSize(16000,16,2);
                a=new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION,16000,16,2,Math.max(16000,min));
                byte[] pcm=new byte[192000];int n=0;
                long started=System.currentTimeMillis();
                a.startRecording();
                while(!stopped && n<pcm.length){
                    int len=a.read(pcm,n,Math.min(3200,pcm.length-n));if(len<=0)throw new IOException();n+=len;
                }
                a.stop();a.release();a=null;
                if(stopped)return;
                runOnUiThread(()->info.setText("正在本机识别"));
                String result=handle(this,pcm,started,id,at);
                runOnUiThread(()->info.setText(result));
            }catch(Exception ignored){runOnUiThread(()->info.setText("手机麦克风不可用，未改动。"));}
            finally{if(a!=null)a.release();}
        });
    }
    @Override protected void onStop(){stopped=true;super.onStop();finish();}

    static final class Window {
        private ByteArrayOutputStream clip;
        private long began;
        private int silence;
        boolean feed(Mic s,byte[] frame,int flags,boolean offline){
            if(clip==null){
                if(!offline || (flags&6)==0 || !Reminder.hasActive(s))return false;
                clip=new ByteArrayOutputStream();began=System.currentTimeMillis();silence=0;
            }
            clip.write(frame,0,frame.length);
            silence=(flags&1)!=0?0:silence+1;
            if(clip.size()>=224000 || clip.size()>=64000 && silence>=9){
                byte[] data=clip.toByteArray();long stamp=began;clip=null;
                CPU.execute(()->{
                    String reply=handle(s,data,stamp,null,0);
                    Assistant.UI.post(()->s.localReply(reply));
                });
            }
            return true;
        }
    }
}
