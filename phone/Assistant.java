package top.xinmatrix.secretarylab;

import android.app.KeyguardManager;
import android.content.Context;
import android.os.*;
import java.text.DateFormat;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.*;
import org.json.*;

/** Local display history stays on the handset, separate from model conversation context. */
final class Assistant {
    static final ExecutorService NETWORK=Executors.newSingleThreadExecutor();
    static final Handler UI=new Handler(Looper.getMainLooper());
    static volatile String last="",sources="";
    static volatile long screen;
    static volatile boolean visible;
    static volatile boolean inHistory;
    static volatile JSONObject selected;
    static volatile PhoneData.Result reading;
    static volatile long until;

    static void clear() {
        screen++;
        last=sources="";
        inHistory=false;
        selected=null;
        reading=null;
        draft=null;
    }

    static void display(long turn,String reply,JSONObject match) {
        if (!visible || screen!=turn) return;
        reading=null;
        selected=match;
        sources="";
        inHistory=false;
        last=reply;
        until=SystemClock.elapsedRealtime()+60000;
    }
    static volatile JSONObject draft;
    static volatile long expiry;
    static volatile boolean sending;

    static boolean unlocked(Context c) {
        return !c.getSystemService(KeyguardManager.class).isDeviceLocked();
    }

    static String[] words(JSONArray list) throws JSONException {
        if (list==null) return new String[0];
        String[] words=new String[list.length()];
        for (int i=0;i<words.length;i++) words[i]=list.getString(i);
        return words;
    }

    // Persist only the opaque delivery ticket and status. The computer accepts
    // a ticket only for the paired device that received it.
    private static final ScheduledExecutorService RECEIPTS=Executors.newSingleThreadScheduledExecutor();
    private static final java.util.concurrent.atomic.AtomicBoolean posting=new java.util.concurrent.atomic.AtomicBoolean();

    static void retryReceipts(Context c) {
        if (c.getSharedPreferences("alarm-acks",0).getAll().isEmpty()) return;
        if (!posting.compareAndSet(false,true)) return;
        RECEIPTS.execute(() -> flush(c,0));
    }

    private static void flush(Context c,int attempt) {
        android.content.SharedPreferences prefs=c.getSharedPreferences("alarm-acks",0);
        try {
            for (java.util.Map.Entry<String,?> row:prefs.getAll().entrySet()) {
                String ticket=row.getKey();
                String[] value=String.valueOf(row.getValue()).split(" ");
                if (!ticket.matches("[0-9a-f]{48}") || value.length!=2 ||
                        !value[0].matches("scheduled|existing|failed|unknown") ||
                        !value[1].matches("[0-9]{13}") || System.currentTimeMillis()-Long.parseLong(value[1])>604800000L) {
                    prefs.edit().remove(ticket).commit();
                    continue;
                }
                try (javax.net.ssl.SSLSocket socket=Peer.connect(c,unused -> {})) {
                    socket.setSoTimeout(7000);
                    java.io.BufferedReader in=new java.io.BufferedReader(new java.io.InputStreamReader(
                        socket.getInputStream(),java.nio.charset.StandardCharsets.US_ASCII));
                    java.io.OutputStream out=socket.getOutputStream();
                    if (!"READY alarm-ack/1".equals(Peer.authenticate(in,out,"alarm-ack/1"))) break;
                    out.write((ticket+" "+value[0]+"\n").getBytes(java.nio.charset.StandardCharsets.US_ASCII));
                    out.flush();
                    String ack=in.readLine();
                    if ("OK".equals(ack) || "EXPIRED".equals(ack) || "CONFLICT".equals(ack))
                        prefs.edit().remove(ticket).commit();
                    else break;
                }
            }
        } catch (Exception offline) {
            // Keep the receipt, never reschedule the alarm to retry a report.
        } finally {
            if (attempt<3 && !prefs.getAll().isEmpty())
                RECEIPTS.schedule(() -> flush(c,attempt+1),5L<<attempt,TimeUnit.SECONDS);
            else {
                posting.set(false);
                if (attempt<3 && !prefs.getAll().isEmpty()) retryReceipts(c);
            }
        }
    }

    static String apply(Context c, JSONObject task, boolean voice, JSONObject[] found) throws Exception {
        String ticket=task.optString("delivery");
        if (!"remind".equals(task.optString("action")) || !ticket.matches("[a-f0-9]{48}"))
            return execute(c,task,voice,found,new String[]{"failed"});
        String[] status={"unknown"};
        try {
            return execute(c,task,voice,found,status);
        } finally {
            android.content.SharedPreferences prefs=c.getSharedPreferences("alarm-acks",0);
            if (!prefs.contains(ticket))
                prefs.edit().putString(ticket,status[0]+" "+System.currentTimeMillis()).commit();
            retryReceipts(c);
        }
    }

    private static String execute(Context c, JSONObject task, boolean voice, JSONObject[] found, String[] status) throws Exception {
        String action=task.getString("action");
        if ("save_place".equals(action) || "arrival".equals(action)) return Conditions.place(c,task);
        if ("task_state".equals(action)) return FollowUp.task(c,task);
        if ("result".equals(action) && task.has("revisions") && !task.optBoolean("ambient")){
            String changes=FollowUp.update(c,task.getJSONArray("revisions"));
            return changes.isEmpty()?task.getString("text"):task.getString("text").replace("没有设置或更改提醒。","")+changes;
        }
        if ("alarm_control".equals(action)) return Reminder.control(c,task);
        if ("draft".equals(action)) {
            return task.optBoolean("private")?"请核对聊天对象和范围，确认后才会加密导出到电脑。":"草稿写好了，确认后才会保存。";
        }
        if ("result".equals(action)) return task.getString("text")+
            (task.has("detail")?"\n算式  "+task.getString("detail"):"");
        if ("recall".equals(action) && !unlocked(c)) return "请解锁手机后再查个人记忆。";
        if ("agenda".equals(action)) {
            if (!unlocked(c)) return "请先解锁手机。";
            return Agenda.upcoming(c,task.getInt("hours"));
        }
        boolean reminder="remind".equals(action);
        if (reminder) status[0]="failed";
        boolean recall="recall".equals(action);
        if (!reminder && !recall && !"remember".equals(action)) return "没听明白，请再说一次。";
        NoteStore store=new NoteStore(c);
        JSONArray notes=store.identified();
        if (recall) {
            found[0]=Memories.find(notes,words(task.getJSONArray("terms")));
            return found[0]==null ? "我还没记下这件事。" : found[0].getString("text");
        }
        String text=task.getString("text").trim();
        if (text.isEmpty() || text.length()>500) return "内容长度不符合要求，未保存。";
        long at=reminder ? task.getLong("at") : 0;
        String level=task.optString("level","normal");
        String app=reminder && task.has("sender")?Conditions.resolve(c,task.optString("app")):"";
        if(app==null)return "请先授权通知并选择一个应用，或明确说出已选的应用名称。还没有设置。";
        if(task.has("sender") && !Inbox.listening)return "通知监听尚未连接，请稍后重新设置。";
        if (reminder) {
            if (task.optBoolean("ambient") || !level.matches("normal|important|alarm")) return "未设置提醒。";
            if (at<=System.currentTimeMillis()) return "时间已过，请重新指定。";
            if (!Preflight.notifications(c,"remind")) return "通知未开启，未设置提醒。";
            if (!Reminder.allowed(c)) return "请点手机通知，允许闹钟和提醒，再重新告诉我。这次还没设置。";
        }
        JSONObject fact=task.optJSONObject("fact");
        String repeat=task.optString("repeat");
        if (reminder) at=Schedule.first(at,repeat);
        int index=fact!=null && !reminder ? Memories.latest(notes,fact) : -1;
        if (fact!=null && !reminder) {
            if (index>=0) {
                JSONObject old=notes.getJSONObject(index);
                if (Memories.sameValue(fact,old.getJSONObject("fact"))) return "已经记住了。";
                if (task.optBoolean("ambient")) return "已有不同记录，未自动更改。";
            }
        }
        String source=reminder ? "reminder" : task.optBoolean("ambient") ? "auto" : voice?"voice":"text";
        long interval=task.optLong("interval",0);
        String delivery=task.optString("delivery");
        for (int i=0;i<notes.length();i++) {
            JSONObject item=notes.getJSONObject(i);
            if (reminder && !delivery.isEmpty() && delivery.equals(item.optString("delivery"))) {
                status[0]=Reminder.when(c,item.getString("id"))>0?"existing":"unknown";
                return "已处理过这条请求，请核对本机提醒。";
            }
            if (!Recall.key(item.getString("text")).equals(Recall.key(text))) continue;
            if (!reminder && !item.optBoolean("previous") && (fact==null || i==index)) return "这件事我已经记住了。";
            if (!reminder) continue;
            long other=Reminder.when(c,item.getString("id"));
            if (reminder && other>System.currentTimeMillis() &&
                    task.optString("sender").equals(item.optString("waitFor")) && app.equals(item.optString("waitApp")) &&
                    task.optString("series").equals(FollowUp.prefs(c).getString("series."+item.getString("id"),"")) &&
                    level.equals(Reminder.level(c,item.getString("id"))) &&
                    repeat.equals(Reminder.rule(c,item.getString("id"))) &&
                    (Math.abs(other-at)<1000 || (interval>0 && interval==item.optLong("interval")
                     && Math.abs(other-at)<=30000 && Math.abs(System.currentTimeMillis()-item.optLong("confirmed"))<=30000))) {
                status[0]="existing";
                found[0]=item;
                return "已有相同提醒，保留原定时间，没有重复设置。";
            }
        }
        if (notes.length()>=NoteStore.LIMIT) return "记忆已满，请先整理本机记录。本次未保存。";
        String id=NoteStore.newId();
        JSONObject row=new JSONObject().put("id",id).put("revision",1).put("text",text)
            .put("source",source).put("confirmed",System.currentTimeMillis());
        if (!reminder) row.put("tags",task.getJSONArray("terms"));
        if (reminder && interval>0) row.put("interval",interval);
        if(reminder && task.has("sender"))row.put("waitFor",task.getString("sender")).put("waitApp",app);
        if (reminder && delivery.matches("[a-f0-9]{48}")) row.put("delivery",delivery);
        if (!reminder && fact!=null) row.put("fact",fact);
        if (fact!=null && !reminder) Memories.markPrevious(notes,fact);
        notes.put(row);
        store.save(notes);
        if (!reminder) {
            if (!task.optBoolean("ambient")) found[0]=row;
            return "记住了。";
        }
        status[0]="unknown";
        try {
            Reminder.schedule(c,id,at,repeat,level);
            FollowUp.attach(c,id,task);
            if(task.has("sender"))FollowUp.prefs(c).edit().putBoolean("waiting."+id,true).commit();
            status[0]="scheduled";
            found[0]=row;
            String prep=task.has("travel")?(task.optLong("traffic")>0?"已核对路况，按较长用时倒推。":"按你给的路程和准备时间倒推。"):"";
            return (task.has("sender")?"没有观察到相应新消息才会提醒。":"")+prep+Schedule.label(repeat)+Reminder.label(level)+"，"+DateFormat.getDateTimeInstance(DateFormat.SHORT,
                DateFormat.MEDIUM).format(new Date(at))+"。";
        } catch (Exception e) {
            status[0]="failed";
            return "记下了，但没能设置提醒。";
        }
    }

    static void accept(Context context, JSONObject task, boolean voice, BooleanSupplier live,
                       Consumer<String> speak) {
        Context c=context.getApplicationContext();
        long turn=screen;
        final boolean keep=!voice || Mic.recordMode;
        if ("phone".equals(task.optString("action"))) {
            if(task.optString("kind").startsWith("trip_")){
                if(!task.optBoolean("ambient") && live.getAsBoolean())
                    Journey.handle(c,task.optString("kind"),turn,live,voice?speak:null);
                return;
            }
            if (!task.optBoolean("ambient") && live.getAsBoolean())
                PhoneData.answer(c,task,turn,live,voice?speak:null);
            return;
        }
        JSONObject[] found=new JSONObject[1];
        NoteStore.IO.execute(() -> {
            if (!live.getAsBoolean()) return;
            String answer;
            try { answer=apply(c,task,voice,found); }
            catch (Exception e) { answer="操作未确认，请检查本机记忆与系统权限。"; }
            String reply=answer;
            boolean quiet=task.optBoolean("ambient");
            UI.post(() -> {
                if (quiet || !live.getAsBoolean()) return;
                if (task.optBoolean("private") && (!visible || turn!=screen || !unlocked(c))) {
                    SpeechLog.append(c,true,"请解锁并打开秘书，再查询个人资料。",keep);
                    if (voice && speak!=null) speak.accept("请解锁并打开秘书，再查询个人资料。");
                    return;
                }
                if (("agenda".equals(task.optString("action")) || "recall".equals(task.optString("action"))) && !unlocked(c)) return;
                if ("draft".equals(task.optString("action")) && (!visible || turn!=screen || !unlocked(c))) {
                    if (voice && speak!=null) speak.accept("请打开手机上的秘书，再让我写一次草稿。");
                    return;
                }
                String shortReply=reply;
                String refs="";
                boolean result="result".equals(task.optString("action"));
                if(result && !task.has("revisions")){
                    String brief=task.optString("brief").trim();
                    if(!brief.isEmpty())shortReply=brief;
                    refs=task.optString("sources");
                }
                if("recall".equals(task.optString("action")) && found[0]!=null){
                    JSONObject fact=found[0].optJSONObject("fact");
                    if(fact!=null && !fact.optString("value").isEmpty())
                        shortReply=fact.optString("subject")+"的"+fact.optString("field")+"是"+fact.optString("value")+"。";
                    else if(reply.length()>80)shortReply="找到了这条记忆，完整内容在手机上。";
                }
                JSONObject basis=result && !refs.isEmpty() ? task.optJSONObject("basis") : null;
                SpeechLog.reply(c,shortReply,keep,reply,refs,basis);
                if (turn==screen && visible && unlocked(c)) {
                    if ("draft".equals(task.optString("action"))) {
                        expiry=SystemClock.elapsedRealtime()+180000;
                        draft=task;
                    }
                    display(turn,shortReply,found[0]);
                    inHistory=found[0]==null && draft==null;
                }
                if (voice && speak!=null) speak.accept(shortReply);
            });
        });
    }


}
