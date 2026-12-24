package top.xinmatrix.secretarylab;

import android.content.Context;
import android.widget.Toast;
import org.json.*;

/** A bounded display history, independent of memory retrieval and phone sync. */
final class SpeechLog {
    static final int LIMIT=200;
    static volatile long revision=1;
    private static JSONArray transientRows=new JSONArray();
    private static boolean warned,temporaryRound;

    // The same serial executor orders the wake boundary before its first transcript.
    // Keep the encrypted rows for the existing retention period, but only show this round.
    static void beginRound(Context context,boolean keep) {
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(()->{
            try {
                transientRows=new JSONArray();
                temporaryRound=!keep;
                if(keep) {
                    NoteStore store=new NoteStore(c,true);
                    JSONArray saved=store.load();
                    if(saved.length()>0) {
                        saved.getJSONObject(saved.length()-1).put("endOfRound",true);
                        store.save(saved);
                    }
                }
                revision++;
            } catch(Exception e) {failed(c);}
        });
    }

    private static void failed(Context c) {
        if(warned) return;
        warned=true;
        Assistant.UI.post(()->{
            if(Assistant.visible && Assistant.unlocked(c))
                Toast.makeText(c,"手机上的对话记录暂时不可用",Toast.LENGTH_SHORT).show();
        });
    }

    static void append(Context context,boolean answer,String text,boolean keep) {
        append(context,answer,text,keep,null);
    }

    static void append(Context context,boolean answer,String text,boolean keep,String key) {
        if(text.trim().isEmpty()) return;
        Context c=context.getApplicationContext();
        if(!keep && (!Assistant.visible || !Assistant.unlocked(c))) return;
        long screen=Assistant.screen;
        NoteStore.IO.execute(()->{
            try {
                if(!keep && (!Assistant.visible || screen!=Assistant.screen || !Assistant.unlocked(c))) return;
                NoteStore store=keep?new NoteStore(c,true):null;
                JSONArray rows=keep?store.load():transientRows;
                while(rows.length()>=LIMIT) rows.remove(0);
                rows.put(new JSONObject().put("answer",answer).put("text",text).put("caption",key));
                if(keep) store.save(rows);
                warned=false;
                revision++;
            } catch(Exception e) {failed(c);}
        });
    }

    // A late edit cannot resurrect cleared text or change a different connection's clip.
    static void revise(Context context,String key,String text,boolean keep) {
        if(text.trim().isEmpty() || text.length()>1400) return;
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(()->{
            try {
                if(!keep && (!Assistant.visible || !Assistant.unlocked(c))) return;
                NoteStore store=keep?new NoteStore(c,true):null;
                JSONArray rows=keep?store.load():transientRows;
                for(int i=rows.length()-1;i>=0;i--) {
                    JSONObject row=rows.getJSONObject(i);
                    if(row.optBoolean("endOfRound")) return;
                    if(row.optBoolean("answer") || !key.equals(row.optString("caption"))) continue;
                    row.put("text",text);
                    if(keep) store.save(rows);
                    revision++;
                    return;
                }
            } catch(Exception e) {failed(c);}
        });
    }

    static void clear(Context context) {
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(()->{
            try {
                new NoteStore(c,true).save(new JSONArray());
                transientRows=new JSONArray();
                temporaryRound=false;
                revision++;
            } catch(Exception e) {failed(c);}
        });
    }

    static void clearTemporary() {
        NoteStore.IO.execute(()->{transientRows=new JSONArray();temporaryRound=false;revision++;});
    }

    static void load(Main page,long screen,long version) {
        Context c=page.getApplicationContext();
        NoteStore.IO.execute(()->{
            JSONArray items=new JSONArray();
            try {
                JSONArray saved=temporaryRound?new JSONArray():new NoteStore(c,true).load();
                int first=saved.length();
                while(first>0 && !saved.getJSONObject(first-1).optBoolean("endOfRound")) first--;
                first=Math.max(first,saved.length()+transientRows.length()-LIMIT);
                for(int i=first;i<saved.length();i++)
                    items.put(saved.get(i));
                for(int i=0;i<transientRows.length();i++) items.put(transientRows.get(i));
            } catch(Exception e) {failed(c);}
            Assistant.UI.post(()->page.present(screen,version,items));
        });
    }
}
