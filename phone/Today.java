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
    private static final int UPDATE_JOB=8024;
    private static final String CHANNEL="daily23";
    private static long last;
    private LinearLayout body,phone;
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

    private static JSONObject updateOffer(Context c) {
        try (SSLSocket socket=Peer.connect(c,unused -> {})) {
            socket.setSoTimeout(8000);
            BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
            OutputStream out=socket.getOutputStream();
            String ack=Peer.authenticate(in,out,"status/1");
            if(ack==null || !ack.startsWith("{")) return null;
            JSONObject offer=new JSONObject(ack).optJSONObject("update");
            return Updater.newer(c,offer)?offer:null;
        } catch(Exception ignored) { return null; }
    }

    private static void notifyIfNeeded(Context c) {
        try {
            NotificationManager nm=c.getSystemService(NotificationManager.class);
            if(!nm.areNotificationsEnabled()) return;
            JSONObject result=call(c,new JSONObject().put("op","poll"));
            String rev=revision(result);
            SharedPreferences prefs=c.getSharedPreferences("daily",0);
            nm.createNotificationChannel(new NotificationChannel(CHANNEL,"今日提醒",NotificationManager.IMPORTANCE_DEFAULT));
            if(nm.getNotificationChannel(CHANNEL).getImportance()==NotificationManager.IMPORTANCE_NONE) return;
            if(!rev.isEmpty() && !rev.equals(prefs.getString("seen",""))) {
                PendingIntent open=PendingIntent.getActivity(c,JOB,new Intent(c,Today.class),
                    PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
                nm.notify(JOB,new Notification.Builder(c,CHANNEL).setSmallIcon(android.R.drawable.ic_popup_reminder)
                    .setContentTitle("今日有更新").setContentText("解锁后查看提醒和处理进度")
                    .setVisibility(Notification.VISIBILITY_PRIVATE).setLocalOnly(true)
                    .setAutoCancel(true).setContentIntent(open).build());
                prefs.edit().putString("seen",rev).apply();
            }
            // Remote new-version hint: the periodic job checks status/1 and
            // notifies once per new version even when the app is in background.
            JSONObject offer=updateOffer(c);
            String name=offer==null?"":offer.optString("name");
            if(!name.isEmpty() && !name.equals(prefs.getString("updateSeen",""))) {
                PendingIntent openUpdate=PendingIntent.getActivity(c,UPDATE_JOB,Updater.intent(c,offer.toString()),
                    PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
                nm.notify(UPDATE_JOB,new Notification.Builder(c,CHANNEL).setSmallIcon(android.R.drawable.stat_sys_download)
                    .setContentTitle("可更新至 "+name).setContentText("点开查看更新")
                    .setVisibility(Notification.VISIBILITY_PRIVATE).setLocalOnly(true)
                    .setAutoCancel(true).setContentIntent(openUpdate).build());
                prefs.edit().putString("updateSeen",name).apply();
            }
        } catch(Exception ignored) { /* Try again on the next connection. */ }
    }

    static synchronized void connected(Context context) {
        Context c=context.getApplicationContext();
        long now=SystemClock.elapsedRealtime();
        if(last!=0 && now-last<25000) return;
        last=now;
        FollowUp.sync(context);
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
                if(active==job){FollowUp.sync(this);notifyIfNeeded(this);}
                if(active==job) jobFinished(job,false);
            });
            return true;
        }
        public boolean onStopJob(JobParameters job) {active=null;return false;}
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column,"今天与提醒",27);
        status=label(column,"正在连接电脑…",14);
        button(column,"刷新",v->load("today",null));
        button(column,"按日期查语音日记",v->{
            java.time.LocalDate now=java.time.LocalDate.now();
            showPicker(new DatePickerDialog(this,(p,y,m,d)->journal(java.time.LocalDate.of(y,m+1,d).toString(),"",""),
                now.getYear(),now.getMonthValue()-1,now.getDayOfMonth()));
        });
        button(column,"新建提醒",v->add(""));
        button(column,"统一清单（电脑待办 + 手机提醒）",v->unifiedView());
        phone=new LinearLayout(this);
        phone.setOrientation(LinearLayout.VERTICAL);
        column.addView(phone);
        body=new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        column.addView(body);
    }
    @Override protected void onResume() {
        super.onResume(); visible=true;
        String date=getIntent().getStringExtra("journalDay");
        if(date!=null)journal(date,"",getIntent().getStringExtra("journalUid"));
        else load("today",null);
    }
    @Override protected void onPause() {
        visible=false;generation++;body.removeAllViews();phone.removeAllViews();status.setText("");
        super.onPause();
    }

    private void journal(String date,String before,String uid) {
        if(!visible || !Assistant.unlocked(this)) return;
        int turn=++generation;
        status.setText("正在查日记…");
        IO.execute(()->{
            try {
                JSONObject msg=call(this,new JSONObject().put("op","journal").put("day",date)
                    .put("before",before).put("uid",uid));
                runOnUiThread(()->{
                    if(turn!=generation || !visible || !Assistant.unlocked(this)) return;
                    status.setText(date+" · 语音日记");
                    if(!uid.isEmpty()){
                        if(getIntent().hasExtra("journalDay")){
                            body.removeAllViews();
                            phone.removeAllViews();
                            label(body,msg.optString("time")+"  ·  电脑语音日记",14).setTextColor(android.graphics.Color.parseColor(ACCENT));
                            label(body,msg.optString("raw"),18).setTextIsSelectable(true);
                            label(body,"原话保存在电脑的语音日记中。",14);
                            button(body,"查看当天日记",v->journal(date,"",""));
                            scroll.scrollTo(0,0);
                            return;
                        }
                        prompt("note",msg.optString("time")+" · 原始转写")
                            .setMessage(msg.optString("raw")).setPositiveButton("返回目录",null).show();
                        return;
                    }
                    body.removeAllViews();
                    phone.removeAllViews();
                    label(body,"当天简介",18);
                    label(body,msg.optString("summary"),16);
                    button(body,"回到今天",v->load("today",null));
                    JSONArray entries=msg.optJSONArray("entries");
                    if(entries==null || entries.length()==0) label(body,"这一天没有日记。",15);
                    else for(int i=0;i<entries.length();i++){
                        JSONObject r=entries.optJSONObject(i);
                        label(body,r.optString("time")+"  ·  "+r.optString("kind")+"  ·  "+r.optString("source"),14);
                        button(body,r.optString("title"),v->journal(date,"",r.optString("id")));
                    }
                    String next=msg.optString("before");
                    if(!next.isEmpty()) button(body,"更早的记录",v->journal(date,next,""));
                    scroll.scrollTo(0,0);
                });
            } catch(Exception e){
                runOnUiThread(()->{if(turn==generation) status.setText("日记暂时不可用，请检查电脑归档。");});
            }
        });
    }

    private void localReminders(int turn) {
        phone.removeAllViews();
        NoteStore.IO.execute(()->{
            try {
                JSONArray notes=new NoteStore(this).identified();
                runOnUiThread(()->{
                    if(turn!=generation || !visible || !Assistant.unlocked(this)) return;
                    boolean first=true;
                    for(int i=notes.length()-1;i>=0;i--){
                        JSONObject row=notes.optJSONObject(i);
                        String id=row.optString("id");
                        long at=Reminder.when(this,id);
                        if(at<=0 && !FollowUp.pending(this,id)) continue;
                        if(first){ label(phone,"手机提醒",18);first=false; }
                        String repeat=Reminder.rule(this,id);
                        label(phone,(FollowUp.pending(this,id)?FollowUp.label(FollowUp.state(this,id))+"　":"")+
                            (at>0?Schedule.label(repeat)+" "+java.text.DateFormat.getDateTimeInstance().format(new java.util.Date(at)):""),14);
                        label(phone,row.optString("text"),17);
                        if(repeat.isEmpty()) button(phone,"改期",v->Reminder.choose(this,id,()->load("today",null)));
                        button(phone,repeat.isEmpty()?"完成":"停止重复提醒",v->
                            prompt("calendar","更新提醒").setMessage(repeat.isEmpty()?"完成事项并停止提醒？":"停止重复提醒？原记录仍保留。")
                            .setNegativeButton("返回",null).setPositiveButton("确认",(d,w)->{
                                if(repeat.isEmpty())FollowUp.finish(this,id);else Reminder.cancel(this,id);
                                load("today",null);
                            }).show());
                    }
                });
            } catch(Exception e){
                runOnUiThread(()->{if(turn==generation) label(phone,"暂时无法读取手机提醒",14);});
            }
        });
    }

    private void add(String suggestion) {
        LocalDateTime now=LocalDateTime.now().plusMinutes(15);
        EditText text=new EditText(this);
        text.setHint("提醒我做什么");
        text.setText(suggestion);
        inputStyle(text);
        prompt("calendar","新建提醒").setView(inset(text))
            .setPositiveButton("选择日期",(d,i)->{
                String value=text.getText().toString().trim();
                if(value.isEmpty()||value.length()>300){status.setText("请输入 1 到 300 字。");return;}
                showPicker(new DatePickerDialog(this,(p,y,m,day)->showPicker(new TimePickerDialog(this,(clock,h,min)->{
                    LocalDateTime when=LocalDateTime.of(y,m+1,day,h,min);
                    if(!when.isAfter(LocalDateTime.now())){status.setText("请选择未来的时间。");return;}
                    load("add",new String[]{value,when.toString()});
                },now.getHour(),now.getMinute(),true)),now.getYear(),now.getMonthValue()-1,
                    now.getDayOfMonth()));
            }).setNegativeButton("取消",null).show();
    }

    private void unifiedView() {
        if(!visible||!Assistant.unlocked(this)) return;
        int turn=++generation;
        status.setText("正在合并清单…");
        IO.execute(()->{
            try {
                JSONArray phoneRows=new JSONArray();
                JSONArray notes=new NoteStore(this).identified();
                long now=System.currentTimeMillis();
                for(int i=0;i<notes.length();i++){
                    JSONObject item=notes.optJSONObject(i);
                    String id=item.optString("id");
                    long at=Reminder.when(this,id);
                    boolean pending=FollowUp.pending(this,id);
                    if(at<=now && !pending) continue;
                    if(pending)at=FollowUp.prefs(this).getLong("updated."+id,now);
                    phoneRows.put(new JSONObject().put("id",id).put("text",item.optString("text"))
                        .put("due",java.time.LocalDateTime.ofInstant(java.time.Instant.ofEpochMilli(at),
                            java.time.ZoneId.systemDefault()).withNano(0).toString())
                        .put("done",false).put("repeat",pending?FollowUp.label(FollowUp.state(this,id)):Schedule.kind(Reminder.rule(this,id))));
                }
                JSONObject msg=call(this,new JSONObject().put("op","unified").put("phone",phoneRows));
                runOnUiThread(()->{
                    if(turn!=generation||!visible||!Assistant.unlocked(this)) return;
                    renderUnified(msg);
                });
            } catch(Exception e) {
                runOnUiThread(()->{if(turn==generation) status.setText("暂时无法合并清单，请稍后刷新。");});
            }
        });
    }

    private void renderUnified(JSONObject msg) {
        body.removeAllViews();
        phone.removeAllViews();
        JSONArray items=msg.optJSONArray("items");
        status.setText("电脑待办与手机提醒 · 统一视图");
        if(items==null||items.length()==0){ label(body,"现在没有待办或提醒。",16); return; }
        for(int i=0;i<items.length();i++){
            JSONObject r=items.optJSONObject(i);
            String source="phone".equals(r.optString("source"))?"手机提醒":"电脑待办";
            String state=r.optString("state");
            String tag="open".equals(state)?"待办":("done".equals(state)?"已完成":("cancelled".equals(state)?"已取消":"待定"));
            label(body,source+" · "+tag,14);
            label(body,r.optString("text"),17);
            String due=r.isNull("due")?"":r.optString("due").replace("T"," ").substring(0,Math.min(16,r.optString("due").replace("T"," ").length()));
            if(!due.isEmpty()) label(body,"时间 "+due,13);
            if("pc".equals(r.optString("source"))){
                String id=r.optString("id");
                if("done".equals(state)) button(body,"恢复为待办",v->unifiedChange(id,"reopen"));
                else {
                    button(body,"完成",v->unifiedChange(id,"close"));
                    button(body,"15 分钟后提醒",v->unifiedChange(id,"later"));
                }
            } else if("phone".equals(r.optString("source")) && !"done".equals(state) && !"cancelled".equals(state)){
                String raw=r.optString("id");
                final String noteId=raw.startsWith("phone-")?raw.substring("phone-".length()):raw;
                button(body,"改期",v->Reminder.choose(this,noteId,()->unifiedView()));
                button(body,"完成（取消提醒）",v->prompt("calendar","完成提醒")
                    .setMessage("取消这条手机提醒？原记录仍保留在手机。")
                    .setNegativeButton("返回",null).setPositiveButton("确认",(d,w)->{
                        if(Reminder.rule(this,noteId).isEmpty() || FollowUp.pending(this,noteId))FollowUp.finish(this,noteId);
                        else Reminder.cancel(this,noteId);
                        unifiedView();
                    }).show());
            }
        }
        label(body,"同一内容同一时间已合并为一条。电脑待办可完成/延后；手机提醒可改期或完成（取消提醒）。",13);
    }

    private void unifiedChange(String id,String action) {
        if(!visible||!Assistant.unlocked(this)) return;
        status.setText("正在更新…");
        IO.execute(()->{
            try {
                call(this,new JSONObject().put("op","unified-change").put("id",id).put("action",action));
                runOnUiThread(()->{if(visible&&!isFinishing()) unifiedView();});
            } catch(Exception e) {
                runOnUiThread(()->{if(visible) status.setText("暂时无法更新，请稍后刷新。");});
            }
        });
    }

    private void load(String op,Object arg) {
        if(!visible||!Assistant.unlocked(this)) return;
        int turn=++generation;
        status.setText("正在更新…");body.removeAllViews();
        localReminders(turn);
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
        JSONArray rowsToday=msg.optJSONArray("daily");
        if(rowsToday!=null && rowsToday.length()>0){
            label(body,"今天听到的 · 尚未设提醒",18);
            for(int i=0;i<rowsToday.length();i++){
                JSONObject item=rowsToday.optJSONObject(i);
                label(body,item.optString("text"),16);
                button(body,"确认并选提醒时间",v->add(item.optString("title")));
            }
        } else if(msg.has("daily") && msg.isNull("daily")) label(body,"日记暂时不可用",14);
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
