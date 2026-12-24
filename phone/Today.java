package top.xinmatrix.secretarylab;

import android.app.*;
import android.app.job.*;
import android.content.*;
import android.os.*;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.util.concurrent.*;
import javax.net.ssl.SSLSocket;
import org.json.*;

/** The phone owns presentation. Periodic jobs only request an opaque revision and health. */
public final class Today extends LocalPage {
    private static final ExecutorService IO=Executors.newSingleThreadExecutor();
    private static final int JOB=8023;
    private static final String CHANNEL="daily23";
    private static long last;
    private LinearLayout body;
    private TextView status;
    private int generation;
    private boolean visible;

    static JSONObject call(Context c,JSONObject req) throws Exception {
        try (SSLSocket socket=Peer.connect(c,unused -> {})) {
            socket.setSoTimeout(45000);
            OutputStream out=socket.getOutputStream();
            BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
            if (!"READY agent/1".equals(Peer.authenticate(in,out,"agent/1"))) throw new IOException();
            out.write((req.toString()+"\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
            JSONObject result=new JSONObject(in.readLine());
            if (result.has("error")) throw new IOException();
            return result;
        }
    }

    private static String revision(JSONObject msg) {
        String transfer=msg.optString("transfer");
        return msg.optString("notice")+("error".equals(transfer)||"expired".equals(transfer)||
            "done".equals(transfer)?transfer:"")+(msg.optBoolean("reminders")?"":"check");
    }

    private static void notifyIfNeeded(Context c) {
        try {
            NotificationManager nm=c.getSystemService(NotificationManager.class);
            if(!nm.areNotificationsEnabled()) return;
            JSONObject result=call(c,new JSONObject().put("op","poll"));
            String rev=revision(result);
            SharedPreferences prefs=c.getSharedPreferences("daily",0);
            if (rev.isEmpty() || rev.equals(prefs.getString("seen",""))) return;
            nm.createNotificationChannel(new NotificationChannel(CHANNEL,"今日提醒",NotificationManager.IMPORTANCE_DEFAULT));
            if(nm.getNotificationChannel(CHANNEL).getImportance()==NotificationManager.IMPORTANCE_NONE) return;
            PendingIntent open=PendingIntent.getActivity(c,JOB,new Intent(c,Today.class),
                PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
            nm.notify(JOB,new Notification.Builder(c,CHANNEL).setSmallIcon(android.R.drawable.ic_popup_reminder)
                .setContentTitle("今日有更新").setContentText("解锁后查看提醒和处理进度")
                .setVisibility(Notification.VISIBILITY_PRIVATE).setLocalOnly(true)
                .setAutoCancel(true).setContentIntent(open).build());
            prefs.edit().putString("seen",rev).apply();
        } catch(Exception ignored) { /* Try again on the next connection. */ }
    }

    static synchronized void connected(Context context) {
        Context c=context.getApplicationContext();
        long now=SystemClock.elapsedRealtime();
        if(last!=0 && now-last<25000) return;
        last=now;
        IO.execute(()->{
            try {
                JobScheduler js=c.getSystemService(JobScheduler.class);
                if(js.getPendingJob(JOB)==null)
                    js.schedule(new JobInfo.Builder(JOB,new ComponentName(c,Updates.class))
                        .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true)
                        .setPeriodic(15*60*1000L).build());
            } catch(Exception ignored) {}
            notifyIfNeeded(c);
        });
    }

    public static final class Updates extends JobService {
        private volatile JobParameters active;
        public boolean onStartJob(JobParameters job) {
            active=job;
            IO.execute(()->{
                if(active==job) notifyIfNeeded(this);
                if(active==job) jobFinished(job,false);
            });
            return true;
        }
        public boolean onStopJob(JobParameters job) {active=null;return false;}
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column,"今天",27);
        status=label(column,"正在连接电脑…",14);
        button(column,"刷新",v->load("today",null));
        button(column,"新建提醒",v->add());
        body=new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        column.addView(body);
    }
    @Override protected void onResume() {
        super.onResume(); visible=true;load("today",null);
    }
    @Override protected void onPause() {
        visible=false;generation++;body.removeAllViews();status.setText("");
        super.onPause();
    }

    private void add() {
        LocalDateTime now=LocalDateTime.now().plusMinutes(15);
        EditText text=new EditText(this);
        text.setHint("提醒我做什么");
        new AlertDialog.Builder(this).setTitle("新建提醒").setView(text)
            .setPositiveButton("选择日期",(d,i)->{
                String value=text.getText().toString().trim();
                if(value.isEmpty()||value.length()>300){status.setText("请输入 1 到 300 字。");return;}
                new DatePickerDialog(this,(p,y,m,day)->new TimePickerDialog(this,(clock,h,min)->{
                    LocalDateTime when=LocalDateTime.of(y,m+1,day,h,min);
                    if(!when.isAfter(LocalDateTime.now())){status.setText("请选择未来的时间。");return;}
                    load("add",new String[]{value,when.toString()});
                },now.getHour(),now.getMinute(),true).show(),now.getYear(),now.getMonthValue()-1,
                    now.getDayOfMonth()).show();
            }).setNegativeButton("取消",null).show();
    }

    private void load(String op,Object arg) {
        if(!visible||!Assistant.unlocked(this)) return;
        int turn=++generation;
        status.setText("正在更新…");body.removeAllViews();
        IO.execute(()->{
            try {
                JSONObject request=new JSONObject().put("op",op);
                if(arg instanceof String[]) {
                    String[] pair=(String[])arg;
                    request.put("text",pair[0]).put("at",pair[1]);
                } else if(arg!=null) request.put(arg instanceof Boolean?"value":"id",arg);
                JSONObject msg=call(this,request);
                runOnUiThread(()->{
                    if(turn!=generation||!visible||!Assistant.unlocked(this)) return;
                    render(msg);
                });
            } catch(Exception e) {
                runOnUiThread(()->{if(turn==generation) status.setText("暂时无法核对结果，请稍后刷新。");});
            }
        });
    }

    private void render(JSONObject msg) {
        String transfer=msg.optString("transfer");
        String hint="等待上传";
        switch(transfer) {
            case "idle":hint=msg.optBoolean("configured")?"可以接收文件":"未配置文件接收";break;
            case "processing":hint="正在识别";break;
            case "done":hint="文件已识别";break;
            case "error":hint="接收失败，请核对配置";break;
            case "expired":hint="接收已过期";break;
            case "retry":hint="正在重试";break;
        }
        status.setText((msg.optBoolean("reminders")?"电脑在线":"提醒检查异常")+" · "+hint);
        getSharedPreferences("daily",0).edit().putString("seen",revision(msg)).apply();
        getSystemService(NotificationManager.class).cancel(JOB);
        label(body,msg.optString("brief"),15);
        boolean enabled=msg.optBoolean("active");
        button(body,enabled?"关闭每日简报和日程提醒":"开启每日简报和日程提醒",v->load("enable",!enabled));
        label(body,"单独新建的提醒始终有效。时间按电脑所在地计算，系统省电时通知可能延后。",13);
        JSONArray rows=msg.optJSONArray("items");
        for(int i=0;rows!=null&&i<rows.length();i++) {
            JSONObject r=rows.optJSONObject(i);
            String id=r.optString("id");
            label(body,r.optString("label"),14);
            label(body,r.optString("text"),17);
            if(r.optBoolean("done")) button(body,"恢复",v->load("reopen",id));
            else {
                button(body,"完成",v->load("close",id));
                button(body,"15 分钟后提醒",v->load("later",id));
            }
        }
    }
}
