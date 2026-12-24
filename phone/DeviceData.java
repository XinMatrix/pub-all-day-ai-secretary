package top.xinmatrix.secretarylab;

import android.Manifest;
import android.content.*;
import android.location.*;
import android.media.*;
import android.net.*;
import android.os.*;
import android.text.format.Formatter;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.BooleanSupplier;
import org.json.*;

/** On-demand readings. No persistent tracking, address lookup, identifiers or network names. */
final class DeviceData {
    static final String[] KINDS={"location","battery","network","phone_storage","device","audio"};
    static boolean precise(Context c){return Preflight.granted(c,Manifest.permission.ACCESS_FINE_LOCATION);}
    static boolean available(Context c) {
        LocationManager manager=c.getSystemService(LocationManager.class);
        return manager!=null && (manager.isProviderEnabled(LocationManager.NETWORK_PROVIDER)
            || precise(c) && manager.isProviderEnabled(LocationManager.GPS_PROVIDER));
    }
    static long age(Location p) {return SystemClock.elapsedRealtime()-p.getElapsedRealtimeNanos()/1000000L;}
    static boolean recent(Location p) {
        return p!=null && age(p)>=0 && age(p)<=60000 && p.hasAccuracy() &&
            Float.isFinite(p.getAccuracy()) && p.getAccuracy()>=0 &&
            Math.abs(p.getLatitude())<=90 && Math.abs(p.getLongitude())<=180;
    }
    static Location fix(Context c,BooleanSupplier live) throws Exception {
        LocationManager m=c.getSystemService(LocationManager.class);
        List<String> providers=new ArrayList<>();
        boolean fine=precise(c);
        if (fine) providers.add(LocationManager.GPS_PROVIDER);
        providers.add(LocationManager.NETWORK_PROVIDER);
        final BlockingQueue<Location> updates=new ArrayBlockingQueue<>(12);
        LocationListener listener=new LocationListener(){
            public void onLocationChanged(Location p){if(recent(p)) updates.offer(p);}
            public void onProviderDisabled(String provider){}
            public void onProviderEnabled(String provider){}
            public void onStatusChanged(String provider,int status,Bundle extra){}
        };
        Location best=null;
        try {
            boolean listening=false;
            for(String source:providers) {
                if (!live.getAsBoolean() || !Assistant.unlocked(c)) return null;
                if (!m.isProviderEnabled(source)) continue;
                Location p=m.getLastKnownLocation(source);
                if (recent(p) && (best==null || p.getAccuracy()<best.getAccuracy())) best=p;
                m.requestLocationUpdates(source,0,0,listener,Looper.getMainLooper());
                listening=true;
            }
            if (!listening) return null;
            long deadline=SystemClock.elapsedRealtime()+(best==null?10000:1200);
            while (SystemClock.elapsedRealtime()<deadline) {
                if (!live.getAsBoolean() || !Assistant.unlocked(c) || fine!=precise(c)) return null;
                Location p=updates.poll(200,TimeUnit.MILLISECONDS);
                if (recent(p) && (best==null || p.getAccuracy()<=best.getAccuracy() || age(best)>30000)) {
                    best=p;
                    deadline=Math.min(deadline,SystemClock.elapsedRealtime()+800);
                    if (!fine || best.getAccuracy()<=30) break;
                }
            }
            return recent(best) && fine==precise(c) && live.getAsBoolean() && Assistant.unlocked(c) ? best:null;
        } finally {m.removeUpdates(listener);}
    }
    static void location(Context c,PhoneData.Result r,BooleanSupplier live) throws Exception {
        if (!available(c)) {r.fail("disabled","请打开系统定位，检查可用的定位方式。");return;}
        Location p=fix(c,live);
        if (p==null) {r.fail("stale","没有一分钟内的定位，请稍后在信号好的地方重试。");return;}
        boolean fine=precise(c), mock=p.isFromMockProvider();
        int scale=fine?100000:100;
        double lat=Math.round(p.getLatitude()*scale)/(double)scale;
        double lon=Math.round(p.getLongitude()*scale)/(double)scale;
        int accuracy=Math.max(fine?1:800,Math.round(p.getAccuracy()));
        JSONObject row=new JSONObject().put("latitude",lat).put("longitude",lon)
            .put("accuracyMeters",accuracy).put("time",p.getTime()).put("source",p.getProvider())
            .put("coordinateSystem","android").put("precisePermission",fine).put("mock",mock);
        r.add((mock?"模拟位置  ":"")+(fine?"位置  ":"大致位置  ")+lat+", "+lon+
            "\n精度约 "+accuracy+" 米  ·  "+PhoneData.date(p.getTime()),row);
    }
    static String route(NetworkCapabilities n) {
        if(n==null) return "未连接";
        if(n.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return "VPN";
        if(n.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return "Wi-Fi";
        if(n.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) return "移动数据";
        if(n.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) return "有线网络";
        return "其他网络";
    }
    static void read(Context c,PhoneData.Result r,BooleanSupplier live) throws Exception {
        JSONObject row=new JSONObject();
        switch (r.kind) {
            case "location": location(c,r,live);return;
            case "battery":
                BatteryManager battery=c.getSystemService(BatteryManager.class);
                int percent=battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
                boolean charging=battery.isCharging(),saving=c.getSystemService(PowerManager.class).isPowerSaveMode();
                if(percent<0 || percent>100) {r.fail("unavailable","系统没有提供电量。");return;}
                r.add("电量 "+percent+"%"+(charging?"  ·  正在充电":"  ·  未充电")+(saving?"  ·  省电模式":""),
                    row.put("percent",percent).put("charging",charging).put("powerSave",saving));return;
            case "network":
                ConnectivityManager manager=c.getSystemService(ConnectivityManager.class);
                NetworkCapabilities n=manager.getNetworkCapabilities(manager.getActiveNetwork());
                boolean valid=n!=null && n.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED);
                boolean metered=n!=null && manager.isActiveNetworkMetered();
                r.add(route(n)+(n==null?"":valid?"  ·  可上网":"  ·  互联网连接未确认")+(metered?"  ·  按流量计费":""),
                    row.put("transport",route(n)).put("validated",valid).put("metered",metered));return;
            case "phone_storage":
                StatFs fs=new StatFs(c.getFilesDir().getPath());
                r.add("手机存储可用 "+Formatter.formatFileSize(c,fs.getAvailableBytes())+"，共 "+
                    Formatter.formatFileSize(c,fs.getTotalBytes()),row.put("available",fs.getAvailableBytes())
                    .put("total",fs.getTotalBytes()));return;
            case "audio":
                Set<String> devices=new LinkedHashSet<>();
                for(AudioDeviceInfo d:c.getSystemService(AudioManager.class).getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
                    switch(d.getType()) {
                        case AudioDeviceInfo.TYPE_BLUETOOTH_A2DP: case AudioDeviceInfo.TYPE_BLUETOOTH_SCO:
                        case AudioDeviceInfo.TYPE_BLE_HEADSET: case AudioDeviceInfo.TYPE_BLE_SPEAKER:
                            devices.add("蓝牙音频");break;
                        case AudioDeviceInfo.TYPE_USB_HEADSET: case AudioDeviceInfo.TYPE_WIRED_HEADSET:
                        case AudioDeviceInfo.TYPE_WIRED_HEADPHONES: devices.add("有线耳机");break;
                        case AudioDeviceInfo.TYPE_BUILTIN_SPEAKER: devices.add("手机扬声器");break;
                        case AudioDeviceInfo.TYPE_BUILTIN_EARPIECE: devices.add("听筒");break;
                        default: devices.add("其他音频设备");
                    }
                }
                r.add("可用输出  "+String.join("、",devices),row.put("outputs",new JSONArray(devices)));return;
            case "device":
                String zone=TimeZone.getDefault().getID();
                r.add(Build.MODEL+"  ·  Android "+Build.VERSION.RELEASE+"\n"+zone+"  ·  "+PhoneData.date(r.measured),
                    row.put("model",Build.MODEL).put("android",Build.VERSION.RELEASE).put("zone",zone));return;
            default: throw new IllegalArgumentException();
        }
    }
}
