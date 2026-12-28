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
    private LinearLayout body,phone,advice;
    private int adviceTurn;
    private TextView status;
    private int generation;
    private boolean visible;

    private static SharedPreferences speechSettings(Context c){
        return c.getSharedPreferences("voice-context", MODE_PRIVATE);
    }

    private void speechOption(String key,String title,String note){
        SharedPreferences settings=speechSettings(this);
        CheckBox option=new CheckBox(this);
        option.setText(title);
        option.setChecked(settings.getBoolean(key,false));
        option.setOnCheckedChangeListener((v,on)->settings.edit().putBoolean(key,on).apply());
        column.addView(option);
        label(column,note,14);
    }

    // Existing fixes only. Never request permission, start a sensor or transmit coordinates.
    private static void placeHint(Context c,JSONObject req)throws Exception{
        if(!DeviceData.precise(c) || !DeviceData.available(c))return;
        android.location.LocationManager manager=c.getSystemService(android.location.LocationManager.class);
        android.location.Location point=null;
        for(String source:manager.getProviders(true)){
            android.location.Location p=manager.getLastKnownLocation(source);
            if(!DeviceData.recent(p) || p.isFromMockProvider() || p.getAccuracy()>80)continue;
            if(point==null || DeviceData.age(p)<DeviceData.age(point))point=p;
        }
        if(point==null)return;
        String place=null;
        if(point.hasSpeed() && point.hasSpeedAccuracy() && point.getSpeed()-point.getSpeedAccuracyMetersPerSecond()>1){
            place="移动中";
        }else{
            JSONArray notes=new NoteStore(c).identified();
            for(int i=0;i<notes.length();i++){
                JSONObject row=notes.getJSONObject(i);
                String pin=row.optString("pin");
                if(!"家".equals(pin) && !"公司".equals(pin))continue;
                float[] distance=new float[1];
                android.location.Location.distanceBetween(point.getLatitude(),point.getLongitude(),
                    row.getDouble("latitude"),row.getDouble("longitude"),distance);
                if(distance[0]+point.getAccuracy()<=150){
                    if(place!=null && !place.equals(pin+"附近"))return;
                    place=pin+"附近";
                }
            }
        }
        if(place!=null && DeviceData.recent(point) && DeviceData.precise(c))
            req.put("place",place).put("age_ms",DeviceData.age(point));
    }

    static void shareWake(Context c,String token){
        if(token.isEmpty() || !speechSettings(c).getBoolean("share",false))return;
        new Thread(()->{
            try{
                JSONObject req=new JSONObject().put("op","voice_context").put("token",token);
                BatteryManager battery=c.getSystemService(BatteryManager.class);
                if(battery!=null){
                    int n=battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
                    if(n>=0 && n<=100)req.put("battery",n);
                    req.put("charging",battery.isCharging());
                }
                try{placeHint(c,req);}catch(Exception unavailable){}
                if(speechSettings(c).getBoolean("share",false))call(c,req);
            }catch(Exception unavailable){}
        },"voice-context").start();
    }

    private static boolean availableForAdvice(Context c){
        int hour=LocalDateTime.now().getHour();
        return hour>=9 && hour<21 && speechSettings(c).getBoolean("announce",false)
            && WechatNotice.locked(c) && Mic.noticeSession()!=null
            && SystemClock.elapsedRealtime()>Mic.heardUntil+15000
            && c.getSystemService(NotificationManager.class).getCurrentInterruptionFilter()==NotificationManager.INTERRUPTION_FILTER_ALL;
    }

    static void receipt(Context c,String proposal,String event){
        if(proposal==null||proposal.isEmpty())return;
        Context app=c.getApplicationContext();
        IO.execute(()->{
            try{
                call(app,new JSONObject().put("op","advice").put("action","receipt")
                    .put("proposal",proposal).put("event",event));
            }catch(Exception offline){/* Delivery is unknown. Don't guess or replay the speech. */}
        });
    }

    private TextView pendingView;
    private String pendingProposal;
    private void reportVisible(){
        TextView view=pendingView;
        if(view==null||!visible||!hasWindowFocus()||!Assistant.unlocked(this)||!view.isShown())return;
        android.graphics.Rect bounds=new android.graphics.Rect();
        if(view.getGlobalVisibleRect(bounds)&&bounds.height()>=view.getLineHeight()){
            pendingView=null;
            receipt(this,pendingProposal,"visible");
        }
    }

    @Override public void onWindowFocusChanged(boolean focus){
        super.onWindowFocusChanged(focus);
        if(focus)reportVisible();
    }

    private static void suggestIfIdle(Context c){
        try{
            if(!availableForAdvice(c))return;
            JSONObject result=call(c,new JSONObject().put("op","advice").put("action","view"));
            JSONObject card=result.optJSONObject("card");
            if(!result.optBoolean("enabled") || card==null || !card.optBoolean("announce",false))return;
            String id=card.optString("proposal",card.getString("created"));
            String speech=card.getString("advice").trim();
            double expires=Math.min(card.getDouble("expires"),card.optDouble("voice_until",0));
            if(speech.isEmpty() || speech.length()>100 || speech.contains("://"))return;
            Assistant.UI.post(()->{
                Mic session=Mic.noticeSession();
                SharedPreferences prefs=speechSettings(c);
                if(session==null || !availableForAdvice(c) || expires<=System.currentTimeMillis()/1000.0
                        || id.equals(prefs.getString("offered","")))return;
                boolean queued=session.playNotice("advice-"+id,speech);
                if(queued)prefs.edit().putString("offered",id).apply();
                receipt(c,card.optString("proposal"),queued?"queued":"failed");
            });
        }catch(Exception unavailable){}
    }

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
                if(active==job)suggestIfIdle(getApplicationContext());
                if(active==job) jobFinished(job,false);
            });
            return true;
        }
        public boolean onStopJob(JobParameters job) {active=null;return false;}
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        scroll.setOnScrollChangeListener((v,x,y,oldX,oldY)->reportVisible());
        label(column,"今天与提醒",27);
        status=label(column,"正在连接电脑…",14);
        button(column,"刷新",v->{load("today",null);advice("view",null,null);});
        speechOption("share","说话时参考手机状态","唤醒后把电量、充电状态和最近一分钟能判断出的家附近、公司附近或移动中，交给配对电脑和 DeepSeek 辅助理解。不会发送坐标。关闭后下次唤醒不再分享。");
        speechOption("announce","空闲时用耳麦听有时限的建议","还需要开启主动建议。上午九点到晚上九点，锁屏、耳麦空闲且没开勿扰时，只读经复核、现在听才有用的短建议，其他的留在本页。");
        advice=new LinearLayout(this);
        advice.setOrientation(LinearLayout.VERTICAL);
        advice.setBackground(surface(PANEL,18));
        advice.setPadding(dp(14),dp(8),dp(14),dp(14));
        column.addView(advice);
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
        else {load("today",null);advice("view",null,null);}
    }
    @Override protected void onPause() {
        treeTurn++;
        if(treeDialog!=null)treeDialog.dismiss();
        if(outcomeDialog!=null)outcomeDialog.dismiss();
        financeTurn++;
        if(financeDialog!=null)financeDialog.dismiss();
        adviceTurn++;advice.removeAllViews();
        visible=false;generation++;body.removeAllViews();phone.removeAllViews();status.setText("");
        super.onPause();
    }

    private void advice(String action,JSONObject state,JSONObject fields) {
        if(!visible||!Assistant.unlocked(this)) return;
        pendingView=null;
        int turn=++adviceTurn;
        advice.removeAllViews();
        label(advice,"正在核对主动建议…",14);
        IO.execute(()->{
            try {
                JSONObject req=fields==null?new JSONObject():fields;
                req.put("op","advice").put("action",action);
                if(state!=null){
                    req.put("rev",state.getString("rev"));
                    JSONObject target=state.optJSONObject("card");
                    if(target!=null&&target.has("proposal"))req.put("proposal",target.getString("proposal"));
                }
                JSONObject reply=call(this,req);
                runOnUiThread(()->{
                    if(turn!=adviceTurn||!visible||!Assistant.unlocked(this)) return;
                    if("outcomes".equals(action)){
                        renderAdvice(state);
                        showOutcomes(state,reply);
                    }else renderAdvice(reply);
                    if(reply.has("reminder_saved")){
                        Toast.makeText(this,"电脑提醒已保存",Toast.LENGTH_SHORT).show();
                        load("today",null);
                    }
                });
            } catch(Exception e) {
                runOnUiThread(()->{
                    if(turn!=adviceTurn||!visible||!Assistant.unlocked(this)) return;
                    advice.removeAllViews();
                    label(advice,"confirm_reminder".equals(action)
                        ?"未能确认提醒是否已建，请先刷新电脑清单再核对建议。"
                        :"主动建议暂时不可用，请刷新核对。需电脑端 0.76。",14);
                });
            }
        });
    }

    private AlertDialog outcomeDialog;

    private void outcomePage(JSONObject state,int offset) {
        if(outcomeDialog!=null)outcomeDialog.dismiss();
        try {advice("outcomes",state,new JSONObject().put("offset",offset));}
        catch(JSONException ignored) {}
    }

    private void showOutcomes(JSONObject state,JSONObject reply) {
        ScrollView pane=new ScrollView(this);
        LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20),dp(10),dp(20),dp(18));
        pane.addView(box);
        JSONArray items=reply.optJSONArray("items");
        label(box,"这里只看你愿意试的建议。复盘可能看错，随时可以补充或更正。",14);
        if(items==null||items.length()==0)label(box,"还没有可以回顾的建议。",16);
        for(int i=0;items!=null&&i<items.length();i++){
            JSONObject row=items.optJSONObject(i);
            String id=row.optString("id"),title=row.optString("topic");
            boolean closed=row.optBoolean("closed");
            label(box,"\n"+title+(closed?" · 已结束":" · 跟进中"),18);
            label(box,row.optString("accepted").replace('T',' ')+"\n当时建议　"+row.optString("advice")
                +"\n想验证的是　"+row.optString("check"),15);
            JSONArray facts=row.optJSONArray("feedback");
            for(int j=0;facts!=null&&j<facts.length();j++){
                JSONObject fact=facts.optJSONObject(j);
                label(box,(fact.optBoolean("correction")?"你后来更正　":"你的反馈　")
                    +fact.optString("at").replace('T',' ')+"\n"+fact.optString("text"),15);
            }
            if(row.has("signal"))label(box,"可能有关，还没算作你的反馈\n"+row.optString("signal"),15);
            JSONObject report=row.optJSONObject("review");
            if(report==null)label(box,"还没有可靠的复盘结论。",14);
            else label(box,"我的理解　"+report.optString("finding")
                +"\n还说不准的地方　"+report.optString("limits")
                +"\n适用情况　"+report.optString("scope")
                +"\n下次我会怎么做　"+report.optString("adjust"),16);
            button(box,closed?"更正结果":"补充实际情况",v->{
                if(outcomeDialog!=null)outcomeDialog.dismiss();
                if(closed)giveFeedback(state,"amend_result","更正结果 · "+title,id);
                else recordExperience(state,"补充进展 · "+title,id,true);
            });
        }
        int offset=reply.optInt("offset");
        if(offset>0)button(box,"上一页",v->outcomePage(state,offset-10));
        if(reply.optBoolean("more"))button(box,"下一页",v->outcomePage(state,offset+10));
        AlertDialog dialog=prompt("shield","建议效果复盘").setView(pane).setNegativeButton("关闭",null).create();
        outcomeDialog=dialog;
        dialog.getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE);
        dialog.setOnDismissListener(d->{if(outcomeDialog==dialog)outcomeDialog=null;});
        dialog.show();
    }

    private AlertDialog treeDialog;
    private int treeTurn;

    private void memoryPage(String node,String query,int offset,String leaf,int position){
        if(!visible||!Assistant.unlocked(this))return;
        int turn=++treeTurn;
        IO.execute(()->{
            try{
                JSONObject payload=new JSONObject().put("op","advice").put("action","memory_tree");
                if(leaf.isEmpty())payload.put("node",node).put("query",query).put("offset",offset);
                else payload.put("leaf",leaf).put("offset",position);
                JSONObject page=call(this,payload);
                if(!page.has("count"))throw new IOException();
                runOnUiThread(()->{
                    if(!visible||turn!=treeTurn||!Assistant.unlocked(this))return;
                    ScrollView pane=new ScrollView(this);
                    LinearLayout box=new LinearLayout(this);
                    box.setOrientation(LinearLayout.VERTICAL);
                    box.setPadding(dp(20),dp(8),dp(20),dp(16));pane.addView(box);
                    int count=page.optInt("count");
                    if(!leaf.isEmpty()){
                        label(box,page.optString("source"),14);
                        label(box,page.optString("text"),17).setTextIsSelectable(true);
                        if(position>0)button(box,"上一段",v->memoryPage(node,query,offset,leaf,position-2000));
                        if(position+2000<count)button(box,"下一段",v->memoryPage(node,query,offset,leaf,position+2000));
                        button(box,"返回列表",v->memoryPage(node,query,offset,"",0));
                    }else{
                        label(box,"总览 · "+page.optInt("total")+" 条原文，已归档 "+page.optInt("filed")
                            +" 条\nAI 目录仅供查找，同一条可出现在多处。",14);
                        EditText field=new EditText(this);
                        field.setHint("搜全部原文、来源或目录名");field.setText(query);field.setSingleLine();
                        field.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(120)});
                        box.addView(field);
                        button(box,"搜索全部",v->memoryPage("",field.getText().toString().trim(),0,"",0));
                        if(!node.isEmpty()||!query.isEmpty())
                            button(box,"返回上一级",v->memoryPage(page.optString("parent"),"",0,"",0));
                        label(box,(query.isEmpty()?treePath(page.optJSONArray("path")):"搜索结果")+" · "+count+" 项",16);
                        JSONArray items=page.optJSONArray("items");
                        for(int i=0;items!=null&&i<items.length();i++){
                            JSONObject row=items.optJSONObject(i);
                            String id=row.optString("id");
                            if(row.has("name")){
                                button(box,row.optString("name")+" · "+row.optInt("count")+" 条",
                                    v->memoryPage(id,"",0,"",0));
                                JSONArray topics=row.optJSONArray("topics");
                                if(topics!=null&&topics.length()>0)label(box,"包含　"+treePath(topics).replace(" / ","、"),14);
                                label(box,"摘录　"+row.optString("example"),14);
                            }else{
                                label(box,row.optString("source"),14);
                                label(box,row.optString("text"),16);
                                button(box,"查看完整原文",v->memoryPage(node,query,offset,id,0));
                                JSONArray links=row.optJSONArray("links");
                                for(int j=0;links!=null&&j<links.length();j++){
                                    JSONObject link=links.optJSONObject(j);
                                    String other=link.optString("id");
                                    if(!other.equals(node))button(box,treePath(link.optJSONArray("path")),
                                        v->memoryPage(other,"",0,"",0));
                                }
                            }
                        }
                        if(offset>0)button(box,"上一页",v->memoryPage(node,query,offset-12,"",0));
                        if(offset+12<count)button(box,"下一页",v->memoryPage(node,query,offset+12,"",0));
                    }
                    AlertDialog dialog=prompt("shield",leaf.isEmpty()?"记忆目录与原文搜索":"原文")
                        .setView(pane).setNegativeButton("关闭",null).create();
                    AlertDialog old=treeDialog;
                    treeDialog=dialog;
                    if(old!=null)old.dismiss();
                    dialog.getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE);
                    dialog.setOnDismissListener(d->{if(treeDialog==dialog){treeTurn++;treeDialog=null;}});
                    dialog.show();
                });
            }catch(Exception failure){
                runOnUiThread(()->{
                    if(visible&&turn==treeTurn&&Assistant.unlocked(this)){
                        if(treeDialog!=null)treeDialog.dismiss();
                        Toast.makeText(this,"资料或连接有变化，请重新打开目录。",Toast.LENGTH_LONG).show();
                    }
                });
            }
        });
    }

    private static String treePath(JSONArray path){
        if(path==null||path.length()==0)return "记忆总览";
        StringBuilder title=new StringBuilder();
        for(int i=0;i<path.length();i++){
            if(i>0)title.append(" / ");
            title.append(path.optString(i));
        }
        return title.toString();
    }

    private AlertDialog financeDialog;
    private int financeTurn;

    private void financeRequest(String action,JSONObject payload,TextView result){
        if(!visible||!Assistant.unlocked(this))return;
        int turn=++financeTurn;
        if(result!=null)result.setText("正在核对…");
        IO.execute(()->{
            try{
                JSONObject reply=call(this,payload.put("op","advice").put("action",action));
                runOnUiThread(()->{
                    if(!visible||turn!=financeTurn||!Assistant.unlocked(this))return;
                    if("preview_finance".equals(action)){
                        result.setText("本次试算，尚未保存\n"+financeText(reply));
                    }else if("finance".equals(action)){
                        editFinance(reply);
                    }else{
                        if(financeDialog!=null)financeDialog.dismiss();
                        Toast.makeText(this,"已保存到配对电脑",Toast.LENGTH_SHORT).show();
                        advice("view",null,null);
                    }
                });
            }catch(Exception failure){
                runOnUiThread(()->{
                    if(!visible||turn!=financeTurn||!Assistant.unlocked(this))return;
                    String note="未能确认。请检查日期、金额与连接，如资料有更新请重新打开。";
                    if(result!=null)result.setText(note);
                    else Toast.makeText(this,note,Toast.LENGTH_LONG).show();
                });
            }
        });
    }

    private static String financeText(JSONObject value){
        if(value.optBoolean("expired"))return "资料已过期，未用于新建议。请更新后再启用。";
        if(!value.has("available"))return "额度未知。可只填自己确定的剩余额度，也可完整填写余额和三笔预留。";
        String text=(value.optBoolean("calculated")?"综合核算后可用 ":"按本人填写的上限可用 ")+value.optString("available")+" 元";
        if(value.has("shortfall"))text+="\n余额比预留少 "+value.optString("shortfall")+" 元";
        if(value.has("over"))text+="\n这笔超出 "+value.optString("over")+" 元";
        if(value.has("remaining"))text+="\n花这笔后还剩 "+value.optString("remaining")+" 元";
        return text;
    }

    private EditText moneyField(LinearLayout box,String title,String value,boolean number){
        label(box,title,15);
        EditText field=new EditText(this);
        field.setSaveEnabled(false);
        if(Build.VERSION.SDK_INT>=26)field.setImportantForAutofill(android.view.View.IMPORTANT_FOR_AUTOFILL_NO);
        if(number)field.setInputType(android.text.InputType.TYPE_CLASS_NUMBER|android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL);
        field.setImeOptions(field.getImeOptions()|android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        field.setText(value);
        field.setHint(number?"元，未知留空":"");
        box.addView(field);
        return field;
    }

    private void editFinance(JSONObject reply){
        JSONObject data=reply.optJSONObject("data");
        if(data==null||reply.optJSONObject("result")==null)return;
        if(financeDialog!=null)financeDialog.dismiss();
        ScrollView pane=new ScrollView(this);
        LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);box.setPadding(dp(22),dp(8),dp(22),dp(16));pane.addView(box);
        label(box,"手动快照 · 人民币 · 不查银行，不自动扣账。资料由配对电脑加密保存。"+reply.optString("at"),14);
        label(box,financeText(reply.optJSONObject("result")),17);
        java.time.LocalDate today=java.time.LocalDate.now();
        EditText until=moneyField(box,"有效期至（含当天，年-月-日）",data.optString("until",
            today.withDayOfMonth(today.lengthOfMonth()).toString()),false);
        java.util.Map<String,EditText> inputs=new java.util.LinkedHashMap<>();
        inputs.put("limit",moneyField(box,"这段时间还愿意花的总上限（可只填这项）",data.optString("limit"),true));
        label(box,"可选核算",18);
        label(box,"下列四项填全才核算。确实没有就填 0，未知留空。只扣尚未支付且未从余额扣除的款项，每笔只算一次。核算后与自定上限取较小值。",14);
        String[] keys={"cash","essential","due","reserve","assets","debt","expected","economize","prioritize","exceptions","shared"};
        String[] titles={"当前可动用的余额（扣下列款项前）","截止前的必要开支（不含还款）","截止前的待还款","另留的备用金",
            "其他资产估值（不含余额）","剩余负债总额","预计到账收入","什么情况下省一些","更愿意为什么花钱","哪些情况例外","多人一起消费时，希望怎么商量和分担"};
        for(int i=0;i<keys.length;i++){
            if(i==4)label(box,"仅自己查看 · 这三项不参与额度计算",17);
            if(i==7)label(box,"消费偏好 · 每项最多 240 字，不填账号或密码",17);
            inputs.put(keys[i],moneyField(box,titles[i],data.optString(keys[i]),i<7));
        }
        label(box,"下列授权各自可选。开启主动建议后，电脑会在消费建议复核和项目比较时将所选内容与截止日交给 DeepSeek。偏好按原文发送。取消勾选并保存可停止后续共享。",14);
        CheckBox amount=new CheckBox(this),values=new CheckBox(this);
        amount.setText("共享核算后的可用上限");amount.setChecked(data.optBoolean("share_limit"));box.addView(amount);
        values.setText("共享上面的消费偏好原文");values.setChecked(data.optBoolean("share_values"));box.addView(values);
        EditText price=moneyField(box,"想试算的一笔费用（不保存）","",true);
        TextView result=label(box,"",16);
        AlertDialog dialog=prompt("shield","预算与消费偏好").setView(pane).setNegativeButton("取消",null)
            .setNeutralButton("试算",null).setPositiveButton("保存",null).create();
        financeDialog=dialog;
        dialog.getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE);
        dialog.setOnDismissListener(d->{if(financeDialog==dialog){financeTurn++;financeDialog=null;}});
        dialog.show();
        for(int id:new int[]{AlertDialog.BUTTON_NEUTRAL,AlertDialog.BUTTON_POSITIVE}){
            dialog.getButton(id).setOnClickListener(v->{
                try{
                    boolean preview=id==AlertDialog.BUTTON_NEUTRAL;
                    JSONObject form=new JSONObject().put("until",until.getText().toString().trim())
                        .put("share_limit",amount.isChecked()).put("share_values",values.isChecked());
                    for(String key:inputs.keySet())form.put(key,inputs.get(key).getText().toString().trim());
                    JSONObject req=new JSONObject().put("data",form).put("finance_rev",reply.optString("finance_rev"));
                    if(preview)req.put("price",price.getText().toString().trim());
                    financeRequest(preview?"preview_finance":"save_finance",req,result);
                    pane.post(()->pane.fullScroll(android.view.View.FOCUS_DOWN));
                }catch(JSONException ignored){}
            });
        }
    }

    private void editAdvice(JSONObject state) {
        LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(22),dp(10),dp(22),0);
        label(box,"允许电脑定期将已分享记忆、日记片段、电脑待办和本页反馈交给 DeepSeek 分析，产生接口费用。平时从交流里整理正在发生的事和项目进展，可查看依据、隐藏误判。每周回顾进展，每月看长期方向。项目取舍按需额外调用模型，每天最多一次。值得说才显示，可单独开启耳麦播报。会把建议显示、打开依据和播报状态回传配对电脑，供后续复盘。不会替你执行。关闭会停止后续研究，保留反馈。",15);
        CheckBox enable=new CheckBox(this);
        enable.setText("开启主动建议");enable.setChecked(state.optBoolean("enabled"));box.addView(enable);
        CheckBox files=new CheckBox(this);
        files.setText("也允许分析已登记的项目和已导入的文件");
        files.setChecked(state.optBoolean("files"));box.addView(files);
        CheckBox voiceFollow=new CheckBox(this);
        if(state.optBoolean("voice_follow_supported")){
            voiceFollow.setText("允许用语音回顾和跟进建议");
            voiceFollow.setChecked(state.optBoolean("voice_follow"));
            box.addView(voiceFollow);
            label(box,"主动建议开启且声音识别为本人时，按需将建议和反馈摘要交给 DeepSeek，可能产生费用。可用语音回顾，确认后才记录。涉及独立消费档案的建议请在页面跟进。声纹识别可能出错。",14);
        }
        label(box,"联网研究会产生额外费用。可以只开一项。研究过的主题可以在这里回看。",14);
        CheckBox daily=new CheckBox(this);
        daily.setText("每天找适合我的新闻、工具和机会");
        daily.setChecked(state.optBoolean("daily"));box.addView(daily);
        CheckBox explore=new CheckBox(this);
        explore.setText("每周走出兴趣圈，研究陌生行业");
        explore.setChecked(state.optBoolean("explore"));box.addView(explore);
        label(box,"也可以指定公开主题，每行一个。会扩展搜索和查阅网页，勿填私人信息。两项都关闭且留空时不搜索。",14);
        EditText topics=new EditText(this);
        topics.setHint("例如  开源无障碍工具");
        topics.setMaxLines(4);
        JSONArray saved=state.optJSONArray("topics");
        for(int i=0;saved!=null&&i<saved.length();i++) topics.append((i==0?"":"\n")+saved.optString(i));
        box.addView(topics);
        ScrollView pane=new ScrollView(this);pane.addView(box);
        prompt("shield","主动建议设置").setView(pane).setNegativeButton("取消",null)
            .setPositiveButton("保存",(d,w)->{
                try {
                    JSONArray list=new JSONArray();
                    for(String line:topics.getText().toString().split("\n"))
                        if(!line.trim().isEmpty()) list.put(line.trim());
                    advice("configure",state,new JSONObject().put("enabled",enable.isChecked())
                        .put("files",files.isChecked()).put("topics",list)
                        .put("voice_follow",voiceFollow.isChecked())
                        .put("daily",daily.isChecked()).put("explore",explore.isChecked()));
                } catch(JSONException ignored) {}
            }).show();
    }

    private void giveFeedback(JSONObject state,String action,String title,String id) {
        if ("result".equals(action)) {
            recordExperience(state,title,id,false);
            return;
        }
        EditText input=new EditText(this);
        input.setHint("写下实际情况，不要填写敏感信息");
        input.setMaxLines(5);
        input.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(900)});
        prompt("mic",title).setView(input).setNegativeButton("取消",null)
            .setPositiveButton("提交",(d,w)->{
                String text=input.getText().toString().trim();
                if(text.isEmpty())return;
                try {advice(action,state,new JSONObject().put("note",text).put("id",id));}
                catch(JSONException ignored) {}
            }).show();
    }

    private void showProgress(JSONObject state,JSONObject item) {
        String title=item.optString("topic"),id=item.optString("id");
        boolean fromVoice=item.optBoolean("from_voice");
        StringBuilder body=new StringBuilder(fromVoice?"你想跟进的事\n":"当时的建议\n").append(item.optString("advice"))
            .append(fromVoice?"\n\n开始跟进　":"\n\n愿意试试　").append(item.optString("accepted").replace('T',' '));
        JSONArray tasks=item.optJSONArray("tasks");
        for(int i=0;tasks!=null && i<tasks.length();i++){
            JSONObject task=tasks.optJSONObject(i);
            if(task==null)continue;
            body.append("\n\n").append(task.optString("title"))
                .append("\n原计划　").append(task.optString("original").replace('T',' '))
                .append("\n现在　").append(task.optString("status").replace('T',' '));
            JSONArray changes=task.optJSONArray("changes");
            if(changes!=null&&changes.length()>0)body.append("\n最近变化");
            for(int j=0;changes!=null&&j<changes.length();j++)
                body.append("\n").append(changes.optString(j).replace('T',' '));
        }
        JSONArray updates=item.optJSONArray("updates");
        if(updates!=null&&updates.length()>0)body.append("\n\n最近反馈");
        for(int i=0;updates!=null&&i<updates.length();i++){
            JSONObject u=updates.optJSONObject(i);
            if(u!=null)body.append("\n").append(u.optString("at").replace('T',' '))
                .append("\n").append(u.optString("note"));
        }
        body.append("\n\n怎样看效果\n").append(item.optString("check"))
            .append("\n\n勾选待办不会结束跟进。提交最终结果后，这次跟进才结束。");
        prompt("shield",title).setMessage(body.toString())
            .setNegativeButton("关闭",null)
            .setNeutralButton("补充进展",(d,w)->recordExperience(state,"补充进展 · "+title,id,true))
            .setPositiveButton("反馈最终结果",(d,w)->recordExperience(state,"结束跟进 · "+title,id,false))
            .show();
    }

    private void recordExperience(JSONObject state,String title,String id,boolean ongoing) {
        LinearLayout form=new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(22),dp(10),dp(22),0);
        label(form,"只填你想说的。没试、没效果和不喜欢是三回事。请勿填写敏感信息。",14);
        String[] keys={"attempt","effect","preference","next"};
        String[] questions={"实际做了什么","结果怎么样","你喜欢或不喜欢哪部分","接下来有什么打算"};
        EditText[] fields=new EditText[keys.length];
        for(int i=0;i<keys.length;i++){
            EditText field=new EditText(this);
            field.setHint(questions[i]);
            field.setMaxLines(4);
            field.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(200)});
            fields[i]=field;
            form.addView(field);
        }
        ScrollView scroll=new ScrollView(this);
        scroll.addView(form);
        prompt("mic",title).setView(scroll).setNegativeButton("取消",null)
            .setPositiveButton("提交",(d,w)->{
                try{
                    JSONObject experience=new JSONObject();
                    StringBuilder note=new StringBuilder();
                    for(int i=0;i<keys.length;i++){
                        String value=fields[i].getText().toString().trim();
                        if(value.isEmpty())continue;
                        experience.put(keys[i],value);
                        if(note.length()>0)note.append('\n');
                        note.append(questions[i]).append("　").append(value);
                    }
                    if(note.length()==0)return;
                    JSONObject payload=new JSONObject().put("id",id);
                    if(state.optBoolean("progress_supported"))payload.put("experience",experience);
                    else payload.put("note",note.toString());
                    advice(ongoing?"progress":"result",state,payload);
                }catch(JSONException ignored){}
            }).show();
    }

    private void hideOngoing(JSONObject state, JSONObject item) {
        try{
            advice("dismiss_thread",state,new JSONObject().put("id",item.getString("key")));
        }catch(JSONException ignored){}
    }

    private void showOngoing(JSONObject state, JSONObject item) {
        JSONArray events=item.optJSONArray("events");
        if(events==null || events.length()==0)return;
        StringBuilder text=new StringBuilder("从已授权的原话推测，可能认错人或把两件事连在一起。没有创建待办或提醒。");
        if(item.optInt("count")>events.length())text.append("\n仅显示最近几次变化。");
        for(int i=events.length()-1;i>=0;i--){
            JSONObject event=events.optJSONObject(i);
            if(event==null)continue;
            text.append("\n\n").append(event.optString("source"))
                .append(event.optBoolean("uncertain")?"":"\n"+event.optString("change"))
                .append("\n原话　「").append(event.optString("quote")).append("」");
        }
        prompt("shield",item.optString("title")).setMessage(text.toString())
            .setPositiveButton("知道了",null)
            .setNeutralButton("这条归纳不对",(d,w)->prompt("shield","不再显示这条归纳？")
                .setMessage("保留原始记录。以后有新进展时，可能形成新的线索。")
                .setNegativeButton("取消",null)
                .setPositiveButton("隐藏这条",(x,y)->hideOngoing(state,item)).show()).show();
    }

    private void showPortfolio(JSONObject state,JSONObject view) {
        StringBuilder text=new StringBuilder("供你决定 · ").append(view.optString("at").replace('T',' '))
            .append("\n").append(view.optString("horizon")).append("\n\n取舍依据\n").append(view.optString("goal"));
        if(view.optInt("omitted")>0)text.append("\n还有 ").append(view.optInt("omitted")).append(" 个项目未纳入这次比较。");
        JSONArray totals=view.optJSONArray("totals");
        if(totals==null||totals.length()==0)text.append("\n暂无可核实的总额度。");
        for(int i=0;totals!=null&&i<totals.length();i++){
            JSONObject t=totals.optJSONObject(i);
            text.append("\n建议分配 ").append(t.optString("assigned")).append(" / ")
                .append(t.optString("limit")).append(t.optString("unit"));
            if(t.optBoolean("incomplete"))text.append("（有项目用量未知，未计入）");
        }
        JSONArray items=view.optJSONArray("items");
        for(int i=0;items!=null&&i<items.length();i++){
            JSONObject p=items.optJSONObject(i);
            text.append("\n\n").append(i+1).append(". ").append(p.optString("title"))
                .append(" · ").append(p.optString("decision")).append("\n").append(p.optString("why"))
                .append("\n").append(p.optString("step"));
            if(!p.isNull("hours"))text.append("\n建议投入 ").append(p.optString("hours")).append(" 小时");
            if(!p.isNull("yuan"))text.append("\n建议新增支出 ").append(p.optString("yuan")).append(" 元");
        }
        JSONArray links=view.optJSONArray("relations");
        if(links!=null&&links.length()>0)text.append("\n\n哪些工作相互影响");
        for(int i=0;links!=null&&i<links.length();i++){
            JSONObject r=links.optJSONObject(i);
            text.append("\n").append(r.optString("a")).append(" 与 ").append(r.optString("b"))
                .append("\n").append(r.optString("how"));
        }
        text.append("\n\n什么时候该改主意\n").append(view.optString("unknown"))
            .append("\n\n参考原文（可能有截取，归属待核对）");
        JSONArray proof=view.optJSONArray("proof");
        for(int j=0;proof!=null&&j<proof.length();j++){
            JSONObject p=proof.optJSONObject(j);
            text.append("\n").append(p.optString("source")).append("\n「").append(p.optString("text")).append("」");
        }
        prompt("shield","项目取舍建议").setMessage(text.toString())
            .setPositiveButton("知道了",null)
            .setNeutralButton("隐藏本次建议",(d,w)->advice("dismiss_portfolio",state,null)).show();
    }

    private void showProject(JSONObject state,JSONObject project) {
        StringBuilder details=new StringBuilder("秘书推测 · ").append(project.optString("at").replace('T',' '))
            .append("\n可能有遗漏，原话的说话人也可能未确认。")
            .append("\n\n为什么放在一起\n").append(project.optString("link"))
            .append("\n\n进展到哪了\n").append(project.optString("stage"));
        JSONArray blocks=project.optJSONArray("blocks");
        details.append("\n\n卡在哪里");
        if(blocks==null||blocks.length()==0)details.append("\n暂时没有明确证据说明哪一步被卡住。");
        for(int i=0;blocks!=null&&i<blocks.length();i++){
            JSONObject block=blocks.optJSONObject(i);
            details.append("\n缺的条件　").append(block.optString("need"))
                .append("\n受影响的事　").append(block.optString("holds"))
                .append("\n原话　「").append(block.optString("quote")).append("」");
        }
        JSONObject proof=project.optJSONObject("proof");
        JSONObject worth=project.optJSONObject("worth");
        if(worth!=null){
            details.append("\n\n还值得做吗 · 建议").append(worth.optString("decision"))
                .append("\n").append(worth.optString("why"))
                .append("\n\n也可能判断错了\n").append(worth.optString("against"))
                .append("\n\n下一步可以考虑\n").append(worth.optString("step"))
                .append("\n\n什么时候重新考虑\n").append(worth.optString("review_if"));
            for(String field:new String[]{"goal","result"}){
                JSONObject ref=worth.optJSONObject(field);
                if(ref==null||proof==null)continue;
                JSONObject source=proof.optJSONObject(ref.optString("id"));
                if(source!=null)details.append("goal".equals(field)?"\n\n目标依据　":"\n\n结果或变化　")
                    .append(source.optString("source")).append("\n「").append(ref.optString("quote")).append("」");
            }
        }else details.append("\n\n下一步可以考虑\n").append(project.optString("next"));
        details.append("\n\n关联事项和依据");
        JSONArray work=project.optJSONArray("work");
        for(int i=0;work!=null&&i<work.length();i++){
            JSONObject part=work.optJSONObject(i);
            details.append("\n\n").append(part.optString("name"));
            JSONArray refs=part.optJSONArray("ids");
            for(int j=0;proof!=null&&refs!=null&&j<refs.length();j++){
                JSONObject source=proof.optJSONObject(refs.optString(j));
                if(source==null)continue;
                if(!source.optString("thread").isEmpty())
                    details.append("\n线索　").append(source.optString("thread"));
                details.append("\n").append(source.optString("source"))
                    .append("\n「").append(source.optString("quote")).append("」");
            }
        }
        prompt("shield",project.optString("title")).setMessage(details.toString())
            .setPositiveButton("知道了",null)
            .setNeutralButton("关联有误",(d,w)->prompt("shield","隐藏这组关联？")
                .setMessage("只隐藏这组归纳，独立事项、项目资料和待办都保留。")
                .setNegativeButton("取消",null)
                .setPositiveButton("隐藏",(x,y)->{
                    try{
                        advice("dismiss_project",state,new JSONObject().put("id",project.getString("key")));
                    }catch(JSONException ignored){}
                }).show()).show();
    }

    private void renderAdvice(JSONObject state) {
        advice.removeAllViews();
        JSONObject card=state.optJSONObject("card");
        if(card!=null) {
            label(advice,card.optString("topic"),18);
            if(!card.optBoolean("announce",false))label(advice,"留给你有空时看",14);
            TextView speech=label(advice,card.optString("advice"),16);
            JSONObject delivery=card.optJSONObject("delivery");
            if(card.has("proposal")&&(delivery==null||!delivery.has("visible"))){
                pendingView=speech;
                pendingProposal=card.optString("proposal");
                speech.post(this::reportVisible);
            }
            if(card.has("cost_cny"))label(advice,"已参考授权的消费背景 · 涉及费用估算 "+card.optString("cost_cny")+" 元",14);
            StringBuilder detail=new StringBuilder(card.optString("why"));
            detail.append("\n\n也可能判断错了\n").append(card.optString("against"));
            detail.append("\n\n怎样验证\n").append(card.optString("check"));
            JSONArray proof=card.optJSONArray("proof");
            for(int i=0;proof!=null&&i<proof.length();i++) {
                JSONObject p=proof.optJSONObject(i);
                detail.append("\n\n").append(p.optString("source")).append("\n「").append(p.optString("quote")).append("」");
                if(!p.optString("query").isEmpty())detail.append("\n搜索词  ").append(p.optString("query"));
            }
            button(advice,"为什么这样建议",v->{
                prompt("shield","依据与取舍").setMessage(detail.toString()).setPositiveButton("知道了",null).show();
                receipt(this,card.optString("proposal"),"details");
            });
            if(card.has("scheduled")){
                label(advice,"已建电脑提醒 · "+card.optString("scheduled").replace('T',' '),14);
            }else if(state.optBoolean("draft_supported")&&card.has("proposal")){
                button(advice,"转成提醒草稿",v->{
                    // Do not copy the body of a private spending review to an ordinary task.
                    String draft=card.has("cost_cny")?"核对这次安排":card.optString("advice");
                    add(draft,state,card.optString("proposal"));
                });
            }
            button(advice,"我试试，之后看效果",v->advice("accept",state,null));
            button(advice,"明天再看",v->advice("later",state,null));
            button(advice,"纠正判断",v->giveFeedback(state,"correct","哪里判断错了",""));
            button(advice,"不再建议这类事",v->prompt("stop","停止这类建议")
                .setMessage(card.optString("topic")).setNegativeButton("取消",null)
                .setPositiveButton("停止",(d,w)->advice("mute",state,null)).show());
        } else if(state.optBoolean("enabled")) {
            String status="目前没有值得打扰你的事";
            switch(state.optString("status")) {
                case "pending":status="等待后台研究";break;
                case "empty":status="暂时没有可用资料";break;
                case "retry":status="本次研究未完成，稍后自动重试";break;
            }
            label(advice,status,14);
        }
        JSONArray tracking=state.optJSONArray("tracking");
        for(int i=0;tracking!=null&&i<tracking.length();i++) {
            JSONObject item=tracking.optJSONObject(i);
            if(state.optBoolean("progress_supported")){
                button(advice,"跟进 · "+item.optString("topic"),v->showProgress(state,item));
            }else{
                button(advice,"反馈结果 · "+item.optString("topic"),
                    v->giveFeedback(state,"result",item.optString("topic"),item.optString("id")));
            }
        }
        JSONObject portfolio=state.optJSONObject("portfolio");
        if(portfolio!=null)button(advice,"项目优先级与取舍",v->showPortfolio(state,portfolio));
        JSONArray projects=state.optJSONArray("projects");
        if(projects!=null && projects.length()>0){
            button(advice,"项目进展 · "+projects.length(),v->{
                String[] titles=new String[projects.length()];
                for(int i=0;i<titles.length;i++){
                    JSONObject project=projects.optJSONObject(i);
                    JSONObject worth=project.optJSONObject("worth");
                    titles[i]=project.optString("title")+(worth==null?"":" · 建议"+worth.optString("decision"))
                        +" · "+project.optString("at").replace('T',' ')
                        +"\n"+project.optString("stage");
                }
                prompt("shield","项目进展 · 待核对").setItems(titles,
                    (d,i)->showProject(state,projects.optJSONObject(i))).setNegativeButton("关闭",null).show();
            });
        }
        JSONArray ongoing=state.optJSONArray("ongoing");
        if(ongoing!=null && ongoing.length()>0){
            button(advice,"从交流中发现的事 · "+ongoing.length(),v->{
                String[] titles=new String[ongoing.length()];
                for(int i=0;i<titles.length;i++){
                    JSONObject item=ongoing.optJSONObject(i);
                    JSONArray events=item.optJSONArray("events");
                    JSONObject last=events.optJSONObject(events.length()-1);
                    titles[i]=item.optString("title")+"　"+item.optInt("count")+" 条原话"
                        +"\n待核对 · "+(last.optBoolean("uncertain")?last.optString("quote"):last.optString("change"));
                }
                prompt("shield","最近的线索 · 待核对").setItems(titles,
                    (d,i)->showOngoing(state,ongoing.optJSONObject(i))).setNegativeButton("关闭",null).show();
            });
        }
        JSONArray research=state.optJSONArray("research");
        if(research!=null&&research.length()>0){
            StringBuilder report=new StringBuilder();
            for(int i=research.length()-1;i>=0;i--){
                JSONObject r=research.optJSONObject(i);
                String type=r.optString("kind");
                report.append(r.optString("date")).append(" · ")
                    .append("daily".equals(type)?"每日发现":"explore".equals(type)?"陌生行业":"指定主题")
                    .append("\n").append(r.optString("topic")).append(" · ")
                    .append(r.optInt("pages")).append(" 条公开资料\n\n");
            }
            button(advice,"看最近研究过什么",v->prompt("shield","研究记录")
                .setMessage(report.toString()).setPositiveButton("知道了",null).show());
        }
        if(state.optBoolean("enabled")&&state.optBoolean("outcomes_supported"))
            button(advice,"建议效果复盘",v->outcomePage(state,0));
        if(state.optBoolean("enabled")&&state.optBoolean("tree_supported"))
            button(advice,"记忆目录与原文搜索",v->memoryPage("","",0,"",0));
        if(state.optBoolean("finance_supported"))button(advice,"预算与消费偏好",v->financeRequest("finance",new JSONObject(),null));
        button(advice,state.optBoolean("enabled")?"主动建议设置":"了解并开启主动建议",v->editAdvice(state));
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
        add(suggestion,null,null);
    }

    private void add(String suggestion,JSONObject state,String proposal) {
        LocalDateTime now=LocalDateTime.now().plusMinutes(15);
        EditText text=new EditText(this);
        text.setHint("提醒我做什么");
        text.setText(suggestion);
        inputStyle(text);
        prompt("calendar",state==null?"新建提醒":"提醒草稿 · 可以修改").setView(inset(text))
            .setPositiveButton("选择日期",(d,i)->{
                String value=text.getText().toString().trim();
                if(value.isEmpty()||value.length()>300){status.setText("请输入 1 到 300 字。");return;}
                showPicker(new DatePickerDialog(this,(p,y,m,day)->showPicker(new TimePickerDialog(this,(clock,h,min)->{
                    LocalDateTime when=LocalDateTime.of(y,m+1,day,h,min);
                    if(!when.isAfter(LocalDateTime.now())){status.setText("请选择未来的时间。");return;}
                    if(state==null){
                        load("add",new String[]{value,when.toString()});
                        return;
                    }
                    if(!visible||!Assistant.unlocked(this))return;
                    prompt("calendar","确认创建电脑提醒")
                        .setMessage(when.toString().replace('T',' ')+"（电脑当地时间）\n"+value+
                            "\n\n确认后加入电脑待办。开启主动建议时，待办文字可交给 DeepSeek 分析，请勿填写敏感信息。")
                        .setNegativeButton("取消",null).setPositiveButton("确认创建",(confirm,which)->{
                            try{
                                advice("confirm_reminder",state,new JSONObject().put("confirmed",true)
                                    .put("proposal",proposal).put("text",value).put("at",when.toString()));
                            }catch(JSONException ignored){}
                        }).show();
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
                runOnUiThread(()->{if(visible&&!isFinishing()){
                    unifiedView();
                    if(Assistant.unlocked(this))advice("view",null,null);
                }});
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
                    if("later".equals(op)||"close".equals(op)||"reopen".equals(op))advice("view",null,null);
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
