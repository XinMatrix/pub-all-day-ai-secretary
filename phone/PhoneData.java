package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.AlarmManager;
import android.content.*;
import android.database.Cursor;
import android.net.Uri;
import android.os.SystemClock;
import android.provider.CalendarContract.Instances;
import android.provider.ContactsContract.CommonDataKinds.Phone;
import android.provider.OpenableColumns;
import java.text.DateFormat;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

/** Read-only, handset-side queries. Neither rows nor permission grants go back to the model. */
final class PhoneData {
    static final int LIMIT=5, FILE_LIMIT=64;
    static final Set<String> TYPES;
    static {
        Set<String> kinds=new HashSet<>(Arrays.asList(
        "contacts","calendar","photos","videos","files","notifications","alarm"));
        Collections.addAll(kinds,DeviceData.KINDS);
        TYPES=Collections.unmodifiableSet(kinds);
    }
    static final ExecutorService READERS=new ThreadPoolExecutor(2,2,0,TimeUnit.SECONDS,
        new ArrayBlockingQueue<>(4),new ThreadPoolExecutor.DiscardOldestPolicy());

    static String clean(String s,int limit) {
        if (s==null) return "";
        s=s.replaceAll("[\\p{Cc}\\p{Cf}]"," ").trim();
        if (s.length()<=limit) return s;
        return s.substring(0,Character.isHighSurrogate(s.charAt(limit-1))?limit-1:limit)+"…";
    }

    static final class Result {
        final String kind;
        final long measured=System.currentTimeMillis();
        final JSONArray rows=new JSONArray();
        final List<String> ids=new ArrayList<>();
        final List<Long> confirmations=new ArrayList<>();
        final Map<Integer,Uri> files=new HashMap<>();
        String status="empty", message="没有找到符合条件的内容。";
        Result(String kind) {this.kind=kind;}
        Result fail(String code,String hint) {status=code;message=hint;return this;}
        void add(String text,JSONObject fields) throws JSONException {
            if (rows.length()>=LIMIT) return;
            ids.add(NoteStore.newId());
            confirmations.add(0L);
            rows.put(fields.put("display",text));
            status="ok";
        }
        boolean full(){return rows.length()>=LIMIT;}
        String render() {
            if (!"ok".equals(status)) return message;
            StringBuilder out=new StringBuilder();
            for(int i=0;i<rows.length();i++) {
                if (i>0) out.append('\n');
                out.append(rows.optJSONObject(i).optString("display"));
            }
            return out.toString();
        }
    }

    static boolean allowed(Context c,String kind) {
        switch(kind) {
            case "location": return Preflight.granted(c,Manifest.permission.ACCESS_COARSE_LOCATION);
            case "contacts": return Preflight.granted(c,Manifest.permission.READ_CONTACTS);
            case "calendar": return Preflight.granted(c,Manifest.permission.READ_CALENDAR);
            case "notifications": return Inbox.authorized(c);
            default: return TYPES.contains(kind);
        }
    }
    static String date(long time) {
        return DateFormat.getDateTimeInstance(DateFormat.SHORT,DateFormat.SHORT).format(new Date(time));
    }
    static boolean matches(String s,String q) {return Recall.key(s).contains(Recall.key(q));}

    static Result query(Context c,String kind,String q) {
        return query(c,kind,q,()->true);
    }
    static Result query(Context c,String kind,String q,java.util.function.BooleanSupplier live) {
        Result r=new Result(kind);
        try {
            if (!Assistant.unlocked(c)) return r.fail("locked","请解锁手机。");
            if (!TYPES.contains(kind) || q.length()>64 || !clean(q,64).equals(q))
                return r.fail("invalid","请换一个简短的查询。");
            if (!allowed(c,kind)) return r.fail("denied","请长按聆听，在管理权限里允许这项查询。");
            switch(kind) {
                case "contacts": contacts(c,r,q); break;
                case "calendar": events(c,r,q); break;
                case "notifications": Inbox.search(c,r,q); break;
                case "alarm":
                    AlarmManager.AlarmClockInfo a=c.getSystemService(AlarmManager.class).getNextAlarmClock();
                    if (a==null) return r.fail("empty","系统没有提供下一次闹钟。");
                    r.add("下一次闹钟  "+date(a.getTriggerTime()),new JSONObject().put("at",a.getTriggerTime()));
                    break;
                case "files": case "photos": case "videos": files(c,r,q);break;
                default: DeviceData.read(c,r,live);
            }
            if (!allowed(c,kind) || !Assistant.unlocked(c)) throw new SecurityException();
            return r;
        } catch (SecurityException e) {return new Result(kind).fail("denied","权限已改变，请检查授权。");}
        catch (Exception e) {return new Result(kind).fail("unavailable","目前无法获取，请稍后再试。");}
    }

    private static void contacts(Context c,Result r,String q) throws Exception {
        if (q.isEmpty()) {r.fail("invalid","请提供联系人姓名或号码片段。");return;}
        Uri uri=Phone.CONTENT_FILTER_URI.buildUpon().appendPath(q).build();
        Set<String> seen=new HashSet<>();
        try(Cursor rows=c.getContentResolver().query(uri,new String[]{Phone.DISPLAY_NAME,Phone.NUMBER},null,null,null)) {
            if (rows==null) throw new IllegalStateException();
            while (!r.full() && rows.moveToNext()) {
                String name=clean(rows.getString(0),60),number=clean(rows.getString(1),48);
                if (number.isEmpty() || !seen.add(name+"\n"+number)) continue;
                r.add(name+"  "+number,new JSONObject().put("name",name).put("number",number));
            }
        }
    }
    private static void events(Context c,Result r,String q) throws Exception {
        long now=System.currentTimeMillis();
        try(Cursor rows=Instances.query(c.getContentResolver(),new String[]{Instances.TITLE,Instances.BEGIN,
                Instances.END,Instances.ALL_DAY,Instances.STATUS},now,now+7*86400000L)) {
            if (rows==null) throw new IllegalStateException();
            while (!r.full() && rows.moveToNext()) {
                String name=clean(rows.getString(0),96);
                if (rows.getInt(4)==Instances.STATUS_CANCELED || !matches(name,q)) continue;
                long at=rows.getLong(1);
                boolean allDay=rows.getInt(3)!=0;
                DateFormat format=DateFormat.getDateInstance(DateFormat.SHORT);
                format.setTimeZone(TimeZone.getTimeZone("UTC"));
                r.add((allDay?format.format(new Date(at))+" 全天":date(at))+"  "+name,
                    new JSONObject().put("title",name).put("begin",at).put("end",rows.getLong(2)).put("allDay",allDay));
            }
        }
    }
    static List<UriPermission> grants(Context c) {
        ArrayList<UriPermission> list=new ArrayList<>();
        for (UriPermission p:c.getContentResolver().getPersistedUriPermissions())
            if (p.isReadPermission()) list.add(p);
        list.sort((a,b)->Long.compare(b.getPersistedTime(),a.getPersistedTime()));
        return list;
    }
    static int grant(Context c,Set<Uri> items) {
        int count=0,free=FILE_LIMIT-grants(c).size();
        for (Uri uri:items) {
            if (free<=0) break;
            if (uri==null || !"content".equals(uri.getScheme())) continue;
            try {
                c.getContentResolver().takePersistableUriPermission(uri,Intent.FLAG_GRANT_READ_URI_PERMISSION);
                count++;free--;
            } catch (RuntimeException ignored) {}
        }
        return count;
    }
    static int forget(Context c) {
        for (UriPermission p:grants(c)) {
            try {c.getContentResolver().releasePersistableUriPermission(p.getUri(),Intent.FLAG_GRANT_READ_URI_PERMISSION);}
            catch(RuntimeException ignored) {}
        }
        return grants(c).size();
    }
    private static void files(Context c,Result r,String q) throws Exception {
        ContentResolver resolver=c.getContentResolver();
        List<UriPermission> selected=grants(c);
        if (selected.isEmpty()) {r.fail("denied","请先在管理权限里选择允许查找的文件。");return;}
        int missing=0;
        for (UriPermission p:selected) {
            if (r.full()) break;
            Uri uri=p.getUri();
            try {
                String type=clean(resolver.getType(uri),80);
                if ("photos".equals(r.kind) && !type.startsWith("image/") ||
                    "videos".equals(r.kind) && !type.startsWith("video/")) continue;
                try (Cursor row=resolver.query(uri,new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE},null,null,null)) {
                    if (row==null || !row.moveToFirst()) {missing++;continue;}
                    String name=clean(row.getString(0),128);
                    if (!matches(name,q)) continue;
                    long size=row.isNull(1)?-1:row.getLong(1);
                    r.files.put(r.rows.length(),uri);
                    r.add(name+"  "+(size<0?"大小未知":android.text.format.Formatter.formatFileSize(c,size)),
                        new JSONObject().put("name",name).put("mime",type).put("bytes",size));
                }
            } catch (RuntimeException e) {missing++;}
        }
        if (missing>0 && r.rows.length()==0) r.fail("unavailable","部分文件不可用，请重新选择。");
    }

    static void answer(Context c,JSONObject task,long turn,java.util.function.BooleanSupplier live,
                       java.util.function.Consumer<String> speak) {
        if (!Assistant.visible || !Assistant.unlocked(c) || turn!=Assistant.screen) {
            if (speak!=null) speak.accept("请打开秘书并解锁手机后再查询。");
            return;
        }
        String kind=task.optString("kind");
        long deadline=SystemClock.elapsedRealtime()+20000;
        READERS.execute(()->{
            if (!live.getAsBoolean() || turn!=Assistant.screen || !Assistant.visible || SystemClock.elapsedRealtime()>=deadline) return;
            Result result=query(c,kind,task.optString("query"),
                ()->live.getAsBoolean() && Assistant.visible && turn==Assistant.screen);
            Assistant.UI.post(()->{
                if (!live.getAsBoolean() || turn!=Assistant.screen || !Assistant.visible || !Assistant.unlocked(c)) return;
                boolean valid=SystemClock.elapsedRealtime()<deadline && (!"ok".equals(result.status) || allowed(c,kind));
                boolean selectable=valid && "ok".equals(result.status) && !"notifications".equals(kind);
                Assistant.display(turn,valid?result.render()+(selectable?"\n\n轻点选择操作":""):"查询已过期，请重试。",null);
                if (selectable) Assistant.reading=result;
                String notice=valid && "ok".equals(result.status)?"结果已显示在手机上。":"请查看手机提示。";
                SpeechLog.append(c,true,notice,true);
                if (speak!=null) speak.accept(notice);
            });
        });
    }
}
