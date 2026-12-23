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
    static volatile String last="";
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

    static String find(JSONArray notes, String[] terms) throws Exception {
        int best=0, count=0;
        JSONObject match=null;
        for (int i=notes.length()-1;i>=0;i--) {
            JSONObject item=notes.getJSONObject(i);
            int rank=Recall.score(item.getString("text"),words(item.optJSONArray("tags")),terms);
            if (rank>best) { match=item; best=rank; count=1; }
            else if (rank>0 && rank==best) count++;
        }
        if (match==null) return "手机记忆里没有找到匹配记录。";
        String stamp=DateFormat.getDateInstance(DateFormat.SHORT).format(new Date(match.getLong("confirmed")));
        return (count>1 ? "匹配到多条，最近一条是" : "找到一条，")+stamp+
            "的"+Sync.source(match.getString("source"))+"。"+match.getString("text");
    }

    private static String apply(Context c, JSONObject task, boolean voice) throws Exception {
        String action=task.getString("action");
        if ("draft".equals(action)) {
            expiry=SystemClock.elapsedRealtime()+180000;
            draft=task;
            return "草稿已生成，请在任务中心核对。尚未写入电脑。";
        }
        if ("result".equals(action)) return task.getString("text")+
            (task.has("detail")?"\n算式  "+task.getString("detail"):"");
        if ("recall".equals(action) && !unlocked(c)) return "请解锁手机后再查个人记忆。";
        NoteStore store=new NoteStore(c);
        JSONArray notes=store.identified();
        if ("recall".equals(action)) return find(notes,words(task.getJSONArray("terms")));
        boolean reminder="remind".equals(action);
        if (!reminder && !"remember".equals(action)) return "无法识别这个操作。";
        String text=task.getString("text").trim();
        if (text.isEmpty() || text.length()>500) return "内容长度不符合要求，未保存。";
        long at=reminder ? task.getLong("at") : 0;
        if (reminder) {
            if (at<=System.currentTimeMillis()) return "时间已过，请重新指定。";
            if (!Preflight.notifications(c,"remind")) return "通知未开启，未设置提醒。";
        }
        String source=reminder ? "reminder" : task.optBoolean("ambient") ? "auto" : voice?"voice":"text";
        for (int i=0;i<notes.length();i++) {
            JSONObject item=notes.getJSONObject(i);
            if (!Recall.key(item.getString("text")).equals(Recall.key(text))) continue;
            if (!reminder) return "本机已有相同内容，没有重复保存。";
            long other=Reminder.when(c,item.getString("id"));
            if (other>0 && Math.abs(other-at)<1000) return "相同时间已有这条提醒。";
        }
        if (notes.length()>=NoteStore.LIMIT) return "记忆已满，请先整理本机记录。本次未保存。";
        String id=NoteStore.newId();
        JSONObject row=new JSONObject().put("id",id).put("revision",1).put("text",text)
            .put("source",source).put("confirmed",System.currentTimeMillis());
        if (!reminder) row.put("tags",task.getJSONArray("terms"));
        notes.put(row);
        store.save(notes);
        if (!reminder) return "已加密保存到手机记忆。";
        try {
            Reminder.schedule(c,id,at);
            return "已设置本机提醒，"+DateFormat.getDateTimeInstance(DateFormat.SHORT,
                DateFormat.MEDIUM).format(new Date(at))+"。";
        } catch (Exception e) {
            return "事项已保存，但提醒未确认，请在个人记忆中检查。";
        }
    }

    static void accept(Context context, JSONObject task, boolean voice, BooleanSupplier live,
                       Consumer<String> speak) {
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(() -> {
            if (!live.getAsBoolean()) return;
            String answer;
            try { answer=apply(c,task,voice); }
            catch (Exception e) { answer="操作未确认，请检查本机记忆与系统权限。"; }
            String reply=answer;
            boolean quiet=task.optBoolean("ambient");
            UI.post(() -> {
                if (quiet) {
                    background=reply;
                    return;
                }
                if (!live.getAsBoolean()) return;
                last=reply;
                if (voice && speak!=null) speak.accept(reply);
            });
        });
    }

    static volatile String background="";
}
