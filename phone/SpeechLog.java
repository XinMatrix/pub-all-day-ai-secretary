package top.xinmatrix.secretarylab;

import android.content.Context;
import android.widget.Toast;
import org.json.*;

/** A bounded display history, independent of memory retrieval and phone sync. */
final class SpeechLog {
    static final int LIMIT=200;
    static volatile long revision=1;
    private static JSONArray transientRows=new JSONArray();
    private static boolean warned;

    private static void failed(Context c) {
        if(warned) return;
        warned=true;
        Assistant.UI.post(()->{
            if(Assistant.visible && Assistant.unlocked(c))
                Toast.makeText(c,"手机上的对话记录暂时不可用",Toast.LENGTH_SHORT).show();
        });
    }

    static void append(Context context,boolean answer,String text,boolean keep) {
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
                rows.put(new JSONObject().put("answer",answer).put("text",text));
                if(keep) store.save(rows);
                warned=false;
                revision++;
            } catch(Exception e) {failed(c);}
        });
    }

    static void clear(Context context) {
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(()->{
            try {
                new NoteStore(c,true).save(new JSONArray());
                transientRows=new JSONArray();
                revision++;
            } catch(Exception e) {failed(c);}
        });
    }

    static void clearTemporary() {
        NoteStore.IO.execute(()->{transientRows=new JSONArray();revision++;});
    }

    static void load(Main page,long screen,long version) {
        Context c=page.getApplicationContext();
        NoteStore.IO.execute(()->{
            JSONArray items=new JSONArray();
            try {
                JSONArray saved=new NoteStore(c,true).load();
                for(int i=Math.max(0,saved.length()+transientRows.length()-LIMIT);i<saved.length();i++)
                    items.put(saved.get(i));
                for(int i=0;i<transientRows.length();i++) items.put(transientRows.get(i));
            } catch(Exception e) {failed(c);}
            Assistant.UI.post(()->page.present(screen,version,items));
        });
    }
}
