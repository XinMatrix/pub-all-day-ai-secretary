package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.hardware.*;
import android.location.*;
import android.os.*;
import android.widget.Toast;
import java.util.*;
import java.util.function.*;
import org.json.*;

/** Session-only, explicitly approved on the unlocked handset. Never sync locations. */
public final class Journey extends Service implements LocationListener, SensorEventListener {
    static volatile Main page;
    static volatile boolean running;
    private static final long MIN=60000, MAX=12*60*MIN;
    private static final int[] PERIODS={1,15,30,60};
    private static String consent;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private long start,last,sampleAt,period;
    private int samples,moving;
    private String session;
    private SensorManager sensors;
    private LocationManager locations;

    static void handle(Context c,String kind,long turn,BooleanSupplier live,Consumer<String> speak){
        Assistant.UI.post(()->{
            if(!live.getAsBoolean())return;
            if("trip_stop".equals(kind)){
                consent=null;
                boolean stopped=c.stopService(new Intent(c,Journey.class));
                String message=stopped?"已停止行程记录。":"没有正在运行的行程记录。";
                Assistant.display(turn,message,null);
                SpeechLog.append(c,true,message,true);
                Assistant.inHistory=true;
                if(speak!=null)speak.accept(message);
                return;
            }
            Main a=page;
            if(a==null || !Assistant.visible || !Assistant.unlocked(c) || turn!=Assistant.screen){
                if(speak!=null)speak.accept("请先解锁并打开秘书。");
                return;
            }
            if("trip_start".equals(kind)){
                if(running){Assistant.display(turn,"已有行程记录在运行。",null);return;}
                final int[] selected={1};
                new AlertDialog.Builder(a).setTitle("只记录这次出行？")
                    .setMessage("精确位置和运动强度仅加密保存在手机。最多持续 12 小时，通知可停止。下次读取或写入时清理超过 7 天的数据。低频采样只看路线，估时请选择每分钟。不会开启录音。")
                    .setNegativeButton("取消",null).setPositiveButton("选择间隔",(d,w)->{
                        if(page!=a || !Assistant.unlocked(a))return;
                        new AlertDialog.Builder(a).setTitle("选择定位间隔")
                          .setSingleChoiceItems(new String[]{"1 分钟 · 估算时长","15 分钟","30 分钟","60 分钟"},1,(v,i)->selected[0]=i)
                          .setNegativeButton("取消",null).setPositiveButton("开始本次记录",(v,i)->{
                            if(page!=a || !Assistant.unlocked(a) || running)return;
                            if(!DeviceData.precise(a) || !Preflight.notifications(a,"journey")){
                                ArrayList<String> permissions=new ArrayList<>();
                                if(!DeviceData.precise(a)){
                                    permissions.add(Manifest.permission.ACCESS_COARSE_LOCATION);
                                    permissions.add(Manifest.permission.ACCESS_FINE_LOCATION);
                                }
                                if(Build.VERSION.SDK_INT>=33 && !Preflight.notifications(a,"journey"))
                                    permissions.add(Manifest.permission.POST_NOTIFICATIONS);
                                if(!permissions.isEmpty())a.requestPermissions(permissions.toArray(new String[0]),86);
                                toast(a,"需要精确位置和通知权限。授权后请重新确认行程。");
                                return;
                            }
                            if(!DeviceData.available(a)){toast(a,"请先打开系统定位。");return;}
                            begin(a,PERIODS[selected[0]]);
                          }).show();
                    }).show();
                if(speak!=null)speak.accept("请在手机上选择间隔并确认。");
                SpeechLog.append(c,true,"请在手机上选择间隔并确认。",true);
                return;
            }
            if("trip_clear".equals(kind)){
                new AlertDialog.Builder(a).setTitle("停止并清除全部行程？")
                  .setNegativeButton("取消",null).setPositiveButton("清除",(d,w)->{
                    if(page!=a || !Assistant.unlocked(a))return;
                    consent=null;
                    running=false;
                    c.stopService(new Intent(c,Journey.class));
                    NoteStore.IO.execute(()->{
                        try{NoteStore.journeys(c).save(new JSONArray());toast(c,"已清除行程。");}
                        catch(Exception e){toast(c,"清除失败，请检查手机存储。");}
                    });
                  }).show();
                return;
            }
            if(!"trip_today".equals(kind) && !"trip_yesterday".equals(kind))return;
            NoteStore.IO.execute(()->{
                try{
                    long now=System.currentTimeMillis();
                    JSONArray data=recent(c,now);
                    Calendar day=Calendar.getInstance();
                    day.setTimeInMillis(now);
                    if("trip_yesterday".equals(kind))day.add(Calendar.DATE,-1);
                    day.set(Calendar.HOUR_OF_DAY,0);day.set(Calendar.MINUTE,0);
                    day.set(Calendar.SECOND,0);day.set(Calendar.MILLISECOND,0);
                    long from=day.getTimeInMillis();day.add(Calendar.DATE,1);
                    String[] out=report(data,from,day.getTimeInMillis());
                    Assistant.UI.post(()->{
                        if(!live.getAsBoolean() || turn!=Assistant.screen || page!=a || !Assistant.unlocked(c))return;
                        Assistant.display(turn,out[0]+out[1],null);
                        SpeechLog.append(c,true,out[0],true);
                        if(speak!=null)speak.accept(out[0]);
                    });
                }catch(Exception err){toast(c,"行程数据无法读取。");}
            });
        });
    }

    private static void toast(Context c,String s){
        Assistant.UI.post(()->Toast.makeText(c,s,Toast.LENGTH_LONG).show());
    }
    static void begin(Context c,int minutes){
        consent=NoteStore.newId();
        try{c.startForegroundService(new Intent(c,Journey.class).putExtra("token",consent).putExtra("period",minutes));}
        catch(RuntimeException err){consent=null;toast(c,"启动失败，请在手机前台重试。");}
    }
    static JSONArray recent(Context c,long now)throws Exception{
        NoteStore book=NoteStore.journeys(c);
        JSONArray all=book.load(),kept=new JSONArray();
        for(int i=Math.max(0,all.length()-10080);i<all.length();i++){
            JSONObject row=all.getJSONObject(i);
            if(row.getLong("at")>=now-7*24*60*MIN)kept.put(row);
        }
        if(kept.length()!=all.length())book.save(kept);
        return kept;
    }
    static String nearest(JSONArray pins,Location fix)throws Exception{
        String found="";
        float[] d=new float[1];
        for(int i=0;i<pins.length();i++){
            JSONObject pin=pins.getJSONObject(i);
            if(!pin.has("pin"))continue;
            Location.distanceBetween(fix.getLatitude(),fix.getLongitude(),pin.getDouble("latitude"),pin.getDouble("longitude"),d);
            if(d[0]+fix.getAccuracy()<=120){
                if(!found.isEmpty())return "";
                found=pin.getString("pin");
            }
        }
        return found;
    }

    static String duration(long ms){return ms<MIN?"不足一分钟":ms/MIN+"分钟";}
    static String[] report(JSONArray points,long from,long to)throws Exception{
        long ride=0,walk=0,stay=0,gap=0;
        int count=0;
        JSONObject prev=null;
        boolean mock=false;
        StringBuilder trail=new StringBuilder();
        String lastPlace="";
        float[] dist=new float[1];
        java.text.SimpleDateFormat clock=new java.text.SimpleDateFormat("HH:mm",Locale.CHINA);
        long shown=0;
        for(int i=0;i<points.length();i++){
            JSONObject p=points.getJSONObject(i);
            long at=p.getLong("at");
            if(at>=from && at<to){
                count++;
                mock|=p.optBoolean("mock");
                String place=p.optString("place");
                if(place.isEmpty())place=String.format(Locale.US,"%.3f, %.3f",p.getDouble("lat"),p.getDouble("lon"));
                if(!place.equals(lastPlace) && (shown==0 || at-shown>=15*MIN || !p.optString("place").isEmpty())){
                    if(trail.length()<650)trail.append("\n").append(clock.format(new Date(at))).append("  ").append(place);
                    lastPlace=place;shown=at;
                }
            }
            if(prev!=null && p.getString("session").equals(prev.getString("session"))){
                long before=prev.getLong("at"),elapsed=at-before;
                long span=Math.min(to,at)-Math.max(from,before);
                if(span>0){
                    mock|=prev.optBoolean("mock") || p.optBoolean("mock");
                    Location.distanceBetween(prev.getDouble("lat"),prev.getDouble("lon"),p.getDouble("lat"),p.getDouble("lon"),dist);
                    double error=prev.getDouble("accuracy")+p.getDouble("accuracy");
                    double low=Math.max(0,dist[0]-error)*1000/elapsed,high=(dist[0]+error)*1000/elapsed;
                    if(elapsed>3*MIN || elapsed<30000 || error>80 || Math.abs(elapsed-(p.getLong("mono")-prev.getLong("mono")))>5000)gap+=span;
                    else if(low>=5 && high<=55)ride+=span;
                    else if(low>=0.45 && high<=2.7 && p.optDouble("motion",-1)>=0.1)walk+=span;
                    else if(dist[0]<=Math.max(10,error) && high<0.85 && p.optDouble("motion",-1)>=0 && p.optDouble("motion",1)<0.1)stay+=span;
                    else gap+=span;
                }
            }
            prev=p;
        }
        if(count==0 && ride+walk+stay+gap==0)return new String[]{"这天没有行程采样，无法估时。",""};
        String s=(mock?"模拟记录。":"")+"仅按已记录区间估算。";
        if(ride>0)s+="疑似乘车"+duration(ride)+"，无法区分驾驶、乘客或其他交通工具。";
        if(walk>0)s+="疑似步行"+duration(walk)+"。";
        if(stay>0)s+="可能停留"+duration(stay)+"。";
        if(gap>0)s+=duration(gap)+"证据不足。";
        if(ride+walk+stay==0)s+="有效采样不足，无法判断出行方式。";
        return new String[]{s,"\n"+count+" 个采样点，部分位置如下"+trail};
    }

    private final Runnable guard=new Runnable(){
        public void run(){
            if(!running || !DeviceData.precise(Journey.this) || !Preflight.notifications(Journey.this,"journey")
                || !DeviceData.available(Journey.this) || SystemClock.elapsedRealtime()-start>=MAX){
                running=false;stopSelf();return;
            }
            ui.postDelayed(this,30000);
        }
    };
    @Override public int onStartCommand(Intent i,int flags,int id){
        if(i!=null && "stop".equals(i.getAction())){running=false;stopSelf();return START_NOT_STICKY;}
        if(running)return START_NOT_STICKY;
        int minutes=i==null?0:i.getIntExtra("period",0);
        if(i==null || consent==null || !consent.equals(i.getStringExtra("token")) || !Assistant.unlocked(this)
            || !DeviceData.precise(this) || !Preflight.notifications(this,"journey")
            || (minutes!=1 && minutes!=15 && minutes!=30 && minutes!=60)){
            consent=null;stopSelf();return START_NOT_STICKY;
        }
        consent=null;session=NoteStore.newId();period=minutes*MIN;
        NotificationManager nm=getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("journey","本次出行",NotificationManager.IMPORTANCE_LOW));
        PendingIntent end=PendingIntent.getService(this,86,new Intent(this,Journey.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE);
        try{
            startForeground(854,new Notification.Builder(this,"journey").setSmallIcon(android.R.drawable.ic_menu_mylocation)
                .setContentTitle("行程记录中 · 每 "+minutes+" 分钟定位").setOngoing(true).setLocalOnly(true)
                .addAction(new Notification.Action.Builder(null,"停止本次记录",end).build()).build());
            locations=getSystemService(LocationManager.class);
            sensors=getSystemService(SensorManager.class);
            start=SystemClock.elapsedRealtime();
            running=true;
            for(String provider:new String[]{"gps","network"})if(locations.isProviderEnabled(provider))
                locations.requestLocationUpdates(provider,period,0,this);
            Sensor acc=sensors.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
            if(acc!=null)sensors.registerListener(this,acc,500000);
            ui.post(guard);
        }catch(RuntimeException err){running=false;stopSelf();toast(this,"没有启动行程记录。");}
        return START_NOT_STICKY;
    }
    public void onSensorChanged(SensorEvent e){
        if(!running || e.timestamp-sampleAt<400000000L)return;
        sampleAt=e.timestamp;
        float[] v=e.values;
        double g=Math.sqrt(v[0]*v[0]+v[1]*v[1]+v[2]*v[2]);
        samples++;
        if(Math.abs(g-9.81)>0.65)moving++;
    }
    public void onAccuracyChanged(Sensor s,int accuracy){}
    public void onLocationChanged(Location p){
        if(!running || !DeviceData.recent(p) || !DeviceData.precise(this) || p.getAccuracy()>60)return;
        long now=SystemClock.elapsedRealtime(),mono=p.getElapsedRealtimeNanos()/1000000L;
        if(mono<start || now-start>=MAX || (last>0 && mono-last<period-5000))return;
        final double motion=samples<20?-1:(double)moving/samples;
        final long at=System.currentTimeMillis()-DeviceData.age(p);
        samples=moving=0;last=mono;
        final Location loc=new Location(p);
        NoteStore.IO.execute(()->{
            try{
                JSONArray rows=recent(this,at);
                String place=nearest(new NoteStore(this).load(),loc);
                rows.put(new JSONObject().put("at",at).put("mono",mono).put("session",session)
                        .put("lat",loc.getLatitude()).put("lon",loc.getLongitude()).put("accuracy",loc.getAccuracy())
                        .put("mock",loc.isFromMockProvider()).put("motion",motion).put("place",place));
                NoteStore.journeys(this).save(rows);
            }catch(Exception err){ui.post(()->{stopSelf();toast(this,"本机加密保存失败，行程记录已停止。");});}
        });
    }
    public void onProviderDisabled(String p){}
    public void onProviderEnabled(String p){}
    public void onStatusChanged(String p,int status,Bundle b){}
    public IBinder onBind(Intent i){return null;}
    public void onDestroy(){
        running=false;
        ui.removeCallbacks(guard);
        if(sensors!=null)sensors.unregisterListener(this);
        try{if(locations!=null)locations.removeUpdates(this);}catch(RuntimeException ignored){}
        super.onDestroy();
    }
}
