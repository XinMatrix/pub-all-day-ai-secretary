package top.xinmatrix.secretarylab;

import android.app.KeyguardManager;
import android.content.Context;
import android.os.*;
import java.text.DateFormat;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.*;
import org.json.*;

/** Personal results stay on the handset. Never put them into audio chat history. */
final class Assistant {
    static final ExecutorService NETWORK=Executors.newSingleThreadExecutor();
    static final Handler UI=new Handler(Looper.getMainLooper());
    static volatile String last="",sources="";
    static volatile long screen;
    static volatile boolean visible;
    static volatile JSONObject selected;
    static volatile PhoneData.Result reading;
    static volatile long until;

    static void clear() {
        screen++;
        last=sources="";
        selected=null;
        reading=null;
        draft=null;
    }

    static void display(long turn,String reply,JSONObject match) {
        if (!visible || screen!=turn) return;
        reading=null;
        selected=match;
        sources="";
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

    private static String apply(Context c, JSONObject task, boolean voice, JSONObject[] found) throws Exception {
        String action=task.getString("action");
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
        if (reminder) {
            if (at<=System.currentTimeMillis()) return "时间已过，请重新指定。";
            if (!Preflight.notifications(c,"remind")) return "通知未开启，未设置提醒。";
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
        for (int i=0;i<notes.length();i++) {
            JSONObject item=notes.getJSONObject(i);
            if (!Recall.key(item.getString("text")).equals(Recall.key(text))) continue;
            if (!reminder && !item.optBoolean("previous") && (fact==null || i==index)) return "这件事我已经记住了。";
            long other=Reminder.when(c,item.getString("id"));
            if (other>0 && Math.abs(other-at)<1000) return "相同时间已有这条提醒。";
        }
        if (notes.length()>=NoteStore.LIMIT) return "记忆已满，请先整理本机记录。本次未保存。";
        String id=NoteStore.newId();
        JSONObject row=new JSONObject().put("id",id).put("revision",1).put("text",text)
            .put("source",source).put("confirmed",System.currentTimeMillis());
        if (!reminder) row.put("tags",task.getJSONArray("terms"));
        if (!reminder && fact!=null) row.put("fact",fact);
        if (fact!=null && !reminder) Memories.markPrevious(notes,fact);
        notes.put(row);
        store.save(notes);
        if (!reminder) {
            if (!task.optBoolean("ambient")) found[0]=row;
            return "记住了。";
        }
        try {
            Reminder.schedule(c,id,at,repeat);
            found[0]=row;
            return Schedule.label(repeat)+"提醒，"+DateFormat.getDateTimeInstance(DateFormat.SHORT,
                DateFormat.MEDIUM).format(new Date(at))+"。";
        } catch (Exception e) {
            return "记下了，但没能设置提醒。";
        }
    }

    static void accept(Context context, JSONObject task, boolean voice, BooleanSupplier live,
                       Consumer<String> speak) {
        Context c=context.getApplicationContext();
        long turn=screen;
        if ("phone".equals(task.optString("action"))) {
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
                    if (voice && speak!=null) speak.accept("请解锁并打开秘书，再查询个人资料。");
                    return;
                }
                if (("agenda".equals(task.optString("action")) || "recall".equals(task.optString("action"))) && !unlocked(c)) return;
                if ("draft".equals(task.optString("action")) && (!visible || turn!=screen || !unlocked(c))) {
                    if (voice && speak!=null) speak.accept("请打开手机上的秘书，再让我写一次草稿。");
                    return;
                }
                if (turn==screen && visible && unlocked(c)) {
                    if ("draft".equals(task.optString("action"))) {
                        expiry=SystemClock.elapsedRealtime()+180000;
                        draft=task;
                    }
                    display(turn,reply,found[0]);
                    if("result".equals(task.optString("action")) && task.has("sources")){
                        sources=task.optString("sources");
                        if(!sources.isEmpty()) last=reply+"\n\n查看出处  ›";
                    }
                }
                if (voice && speak!=null) speak.accept(reply);
            });
        });
    }


}
