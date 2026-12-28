package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.content.pm.ResolveInfo;
import android.os.Bundle;
import android.provider.Settings;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import android.widget.*;
import java.text.DateFormat;
import java.util.*;

public class Inbox extends LocalPage {
    static volatile boolean listening;
    // Only user-selected apps, only newly posted notifications. Never fetch the system backlog.
    private static final Map<String,Entry> cache=Collections.synchronizedMap(new LinkedHashMap<>());
    private static final class Entry {
        String app, text;
        long posted;
    }

    static boolean authorized(Context c) {
        if (android.os.Build.VERSION.SDK_INT<27) return false;
        return c.getSystemService(NotificationManager.class).isNotificationListenerAccessGranted(
            new ComponentName(c,Listener.class));
    }

    private static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("notification_sources",MODE_PRIVATE);
    }

    static Set<String> sources(Context c) {
        return new HashSet<>(prefs(c).getStringSet("apps",Collections.emptySet()));
    }

    static String status(Context c) {
        if (android.os.Build.VERSION.SDK_INT<27) return "其他应用的通知需要 Android 8.1 或更高版本";
        if (!authorized(c)) return "系统通知访问未授权 · 不读取";
        int count=sources(c).size();
        return count==0?"未选择应用 · 不读取":"仅接收已选 "+count+" 个应用的新通知";
    }

    static final String WECHAT="com.tencent.mm";
    static String broadcastStatus(Context c){
        if(contacts(c).isEmpty())return "未开启";
        if(!authorized(c) || !sources(c).contains(WECHAT))return "需要通知权限";
        return "已开启 · "+contacts(c).size()+" 位联系人";
    }
    static Set<String> contacts(Context c){
        return prefs(c).getStringSet("wxContacts",Collections.emptySet());
    }
    public static class Listener extends NotificationListenerService {
        private final BroadcastReceiver unlock=new BroadcastReceiver(){
            public void onReceive(Context c,Intent i){ WechatNotice.cancel(); }
        };
        @Override public void onCreate(){
            super.onCreate();
            IntentFilter filter=new IntentFilter(Intent.ACTION_USER_PRESENT);
            if(android.os.Build.VERSION.SDK_INT>=33)registerReceiver(unlock,filter,Context.RECEIVER_NOT_EXPORTED);
            else registerReceiver(unlock,filter);
        }
        @Override public void onListenerConnected(){listening=true;}
        @Override public void onNotificationPosted(StatusBarNotification item) {
            if (item==null || item.isOngoing() || !authorized(this) ||
                !sources(this).contains(item.getPackageName()) || item.getPackageName().equals(getPackageName()))
                return;
            try {
                Notification n=item.getNotification();
                if (n.visibility==Notification.VISIBILITY_SECRET || (n.flags&Notification.FLAG_GROUP_SUMMARY)!=0)
                    return;
                String title=String.valueOf(n.extras.getCharSequence(Notification.EXTRA_TITLE,""));
                String body=String.valueOf(n.extras.getCharSequence(Notification.EXTRA_TEXT,""));
                if(WECHAT.equals(item.getPackageName()) && listening){
                    WechatNotice.post(this,item,n,title,body);
                }
                if(!title.isEmpty() && !body.isEmpty() && Notification.CATEGORY_MESSAGE.equals(n.category)){
                    String app=item.getPackageName();
                    long posted=item.getPostTime();
                    NoteStore.IO.execute(()->Conditions.message(this,app,title,posted));
                }
                String value=(title+"\n"+body).trim();
                if (value.isEmpty()) return;
                Entry entry=new Entry();
                int limit=Math.min(value.length(),499);
                if (Character.isHighSurrogate(value.charAt(limit-1))) limit--;
                entry.text=value.length()<=500?value:value.substring(0,limit)+"…";
                entry.app=item.getPackageName();
                entry.posted=item.getPostTime();
                cache.remove(item.getKey());
                cache.put(item.getKey(),entry);
                while (cache.size()>20) cache.remove(cache.keySet().iterator().next());
            } catch (RuntimeException ignored) { /* Ignore incompatible notification extras. */ }
        }

        @Override public void onNotificationRemoved(StatusBarNotification item) {
            if (item!=null){
                cache.remove(item.getKey());
                if(WECHAT.equals(item.getPackageName()))WechatNotice.remove(item.getKey());
            }
        }
        @Override public void onListenerDisconnected() { listening=false;WechatNotice.cancel();cache.clear(); }
        @Override public void onDestroy(){listening=false;unregisterReceiver(unlock);WechatNotice.cancel();cache.clear();super.onDestroy();}
    }

    static void search(Context c,PhoneData.Result result,String q) throws Exception {
        Set<String> allow=sources(c);
        if (allow.isEmpty()) {result.fail("denied","请先选择允许查看通知的应用。");return;}
        ArrayList<Entry> items;
        synchronized(cache) {items=new ArrayList<>(cache.values());}
        Collections.reverse(items);
        for (Entry e:items) {
            if (result.full()) break;
            if (!allow.contains(e.app)) continue;
            String app=e.app;
            try {app=c.getPackageManager().getApplicationLabel(
                c.getPackageManager().getApplicationInfo(e.app,0)).toString();}
            catch (Exception ignored) {}
            if (!PhoneData.matches(app+" "+e.text,q)) continue;
            String text=PhoneData.clean(e.text,120);
            result.add(PhoneData.date(e.posted)+"  "+PhoneData.clean(app,40)+"  "+text,
                new org.json.JSONObject().put("posted",e.posted));
        }
    }

    private int fixed;
    private TextView state;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        label(column,"微信耳麦播报",26);
        LinearLayout wx=card("仅播报指定私聊","手机锁屏、电脑已空闲 10 分钟，且耳麦正在聆听时才处理新通知。解锁或断开就跳过，不用手机外放。");
        broadcast=label(wx,"",15);
        button(wx,"设置播报联系人",v -> configure());
        button(wx,"关闭微信播报",v -> {
            prefs(this).edit().remove("wxContacts").apply();
            WechatNotice.cancel();
            render();
        });
        label(column,"其他应用的通知",22);
        label(column,"系统授权范围覆盖多款应用。秘书仅查看你另外勾选的应用新通知。通知可能含私人消息，请谨慎选择。",15);
        LinearLayout box=card("本机暂存","最近 20 条标题与摘要。除单独开启的微信播报外，不会自动发给电脑或模型。");
        state=label(box,"",15);
        button(box,"选择允许的应用",v -> choose());
        button(box,"系统通知访问设置",v -> {
            try { startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)); }
            catch (RuntimeException e) { state.setText("请在系统设置中管理通知访问权限"); }
        });
        button(box,"停止接收并清空暂存",v -> {
            prefs(this).edit().remove("apps").remove("wxContacts").apply();
            WechatNotice.cancel();
            cache.clear();
            render();
        });
        button(column,"查看这次收到的通知",v -> showCurrent());
        fixed=column.getChildCount();
    }

    private TextView broadcast;
    private void configure(){
        EditText input=new EditText(this);
        inputStyle(input);
        input.setHint("填写微信私聊备注名，每行一位");
        input.setText(String.join("\n",contacts(this)));
        input.setMinLines(2);
        prompt("bell","设置微信耳麦播报")
            .setMessage("只填私聊的唯一备注名，别填群名或重名。开启后允许读取微信新通知。匹配的来信和备注名会发给已配对电脑，正文交给 DeepSeek 官方判断和摘要。截断时可能临时显示微信并在本机截图核对当前聊天，随后恢复。不上传截图，不代发消息。")
            .setView(input).setNegativeButton("取消",null)
            .setPositiveButton("同意并开启",(d,w)->{
                Set<String> names=new LinkedHashSet<>();
                for(String s:input.getText().toString().split("\n"))if(!s.trim().isEmpty())names.add(s.trim());
                if(names.isEmpty() || names.size()>50 || names.stream().anyMatch(n->n.length()>64 || n.equals("微信"))){
                    Toast.makeText(this,"请填写 1 至 50 个私聊备注名，每个最多 64 字",Toast.LENGTH_LONG).show();return;
                }
                Set<String> apps=sources(this);
                apps.add(WECHAT);
                WechatNotice.cancel();
                prefs(this).edit().putStringSet("apps",apps).putStringSet("wxContacts",names).apply();
                render();
                if(!authorized(this))try{startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS));}
                catch(RuntimeException ignored){}
            }).show();
    }
    private void choose() {
        Intent launcher=new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        TreeMap<String,String> labels=new TreeMap<>();
        for (ResolveInfo app:getPackageManager().queryIntentActivities(launcher,0)) {
            String pkg=app.activityInfo.packageName;
            if (!pkg.equals(getPackageName())) labels.put(pkg,app.loadLabel(getPackageManager()).toString());
        }
        Set<String> selected=sources(this);
        for (String pkg:selected) if (!labels.containsKey(pkg)) labels.put(pkg,"当前不可见");
        String[] apps=labels.keySet().toArray(new String[0]);
        String[] names=new String[apps.length];
        boolean[] checked=new boolean[apps.length];
        for (int i=0;i<apps.length;i++) {
            checked[i]=selected.contains(apps[i]);
            names[i]=labels.get(apps[i]);
        }
        AlertDialog dialog=prompt("bell","选择通知来源")
            .setMultiChoiceItems(names,checked,(d,index,on) -> checked[index]=on)
            .setNegativeButton("取消",null)
            .setPositiveButton("确认范围",(d,w) -> {
                Set<String> allow=new HashSet<>();
                for (int i=0;i<apps.length;i++) if (checked[i]) allow.add(apps[i]);
                SharedPreferences.Editor edit=prefs(this).edit().putStringSet("apps",allow);
                if(!allow.contains(WECHAT)){edit.remove("wxContacts");WechatNotice.cancel();}
                edit.apply();
                cache.clear();
                render();
            }).create();
        dialog.show();
    }

    @Override protected void onResume() { super.onResume(); render(); }
    @Override protected void onStop() {
        column.removeViews(fixed,column.getChildCount()-fixed);
        super.onStop();
    }

    private void render() {
        state.setText(status(this));
        broadcast.setText(broadcastStatus(this)+"\n"+WechatNotice.status);
        column.removeViews(fixed,column.getChildCount()-fixed);
        if (!authorized(this)) cache.clear();
    }

    private void showCurrent() {
        render();
        Set<String> allow=sources(this);
        ArrayList<Entry> rows=new ArrayList<>(cache.values());
        Collections.reverse(rows);
        if (rows.isEmpty()) label(column,"暂无新通知",15);
        for (Entry entry:rows) {
            if (!allow.contains(entry.app)) continue;
            String stamp=DateFormat.getDateTimeInstance().format(new Date(entry.posted));
            LinearLayout box=card(entry.app,stamp);
            label(box,entry.text,15);
            button(box,"记下来",v -> {
                if (authorized(this) && sources(this).contains(entry.app) && cache.containsValue(entry))
                    startActivity(new Intent(this,Notes.class).putExtra("draft",entry.text)
                        .putExtra("source","notification"));
                else render();
            });
        }
    }
}
