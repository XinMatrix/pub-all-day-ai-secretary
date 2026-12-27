package top.xinmatrix.secretarylab;

import android.content.Context;
import android.widget.Toast;
import org.json.*;

/** Phone-only history. A small hot page and immutable, encrypted older pages. */
final class SpeechLog {
    static final int LIMIT=200;
    static volatile long revision=1;
    private static JSONArray transientRows=new JSONArray();
    private static boolean warned,temporaryRound;
    static volatile int olderPages;
    static volatile int requested;

    // The same serial executor orders the wake boundary before its first transcript.
    // Boundaries stop late edits, never hide earlier rounds.
    static void beginRound(Context context,boolean keep) {
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(()->{
            try {
                transientRows=new JSONArray();
                temporaryRound=!keep;
                requested=0;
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
        write(context,answer,text,keep,key,"","","",null);
    }

    static void caption(Context context,String text,boolean keep,String key,String uid){
        write(context,false,text,keep,key,"","",uid,null);
    }

    static void reply(Context context,String summary,boolean keep,String full,String sources){
        reply(context,summary,keep,full,sources,null);
    }

    static void reply(Context context,String summary,boolean keep,String full,String sources,JSONObject basis){
        write(context,true,summary,keep,null,full.equals(summary)?"":full,sources,"",basis);
    }

    private static void write(Context context,boolean answer,String text,boolean keep,String key,String detail,String sources,String uid,JSONObject basis) {
        write(context,answer,text,keep,key,detail,sources,uid,basis,"",0,"");
    }

    static void caption(Context context,String text,boolean keep,String key,String uid,String raw,long at,String speaker){
        write(context,false,text,keep,key,"","",uid,null,raw,at,speaker);
    }

    private static void write(Context context,boolean answer,String text,boolean keep,String key,String detail,String sources,String uid,JSONObject basis,String raw,long at,String speaker) {
        if(text.trim().isEmpty()) return;
        Context c=context.getApplicationContext();
        if(!keep && (!Assistant.visible || !Assistant.unlocked(c))) return;
        long screen=Assistant.screen;
        NoteStore.IO.execute(()->{
            try {
                if(!keep && (!Assistant.visible || screen!=Assistant.screen || !Assistant.unlocked(c))) return;
                NoteStore store=keep?new NoteStore(c,true):null;
                JSONArray rows=keep?store.load():transientRows;
                if(keep && rows.length()>=LIMIT){
                    int page=rows.getJSONObject(0).optInt("older")+1;
                    JSONArray prior=new JSONArray(),tail=new JSONArray();
                    for(int i=0;i<rows.length();i++)(i<LIMIT/2?prior:tail).put(rows.get(i));
                    // Commit older rows before moving the pointer in the live page.
                    NoteStore.speechPage(c,page).save(prior);
                    tail.getJSONObject(0).put("older",page);
                    rows=tail;
                    if(requested>0)requested++;
                }
                if(!keep)while(rows.length()>=LIMIT)rows.remove(0);
                JSONObject row=new JSONObject().put("answer",answer).put("text",text).put("caption",key)
                    .put("at",System.currentTimeMillis());
                if(!answer && !raw.isEmpty()){
                    row.put("raw",raw);
                    if(at>0)row.put("at",at);
                    if(!speaker.isEmpty())row.put("speaker",speaker);
                }
                if(keep && uid.matches("[a-f0-9]{16}"))row.put("sourceUid",uid);
                if(!detail.isEmpty())row.put("detail",detail);
                if(!sources.isEmpty())row.put("sources",sources);
                if(basis!=null && basis.optJSONArray("entries")!=null && basis.toString().length()<=4096)
                    row.put("basis",basis);
                rows.put(row);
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
                requested=olderPages=0;
                revision++;
                java.io.File[] files=c.getNoBackupFilesDir().listFiles();
                if(files==null)throw new java.io.IOException();
                for(java.io.File f:files)if(f.getName().matches("speech[.]v1[.]page[.][0-9]+([.](bak|new))?")
                        && !f.delete())throw new java.io.IOException();
            } catch(Exception e) {failed(c);}
        });
    }

    static void clearTemporary() {
        NoteStore.IO.execute(()->{transientRows=new JSONArray();temporaryRound=false;revision++;});
    }

    static void locate(Main page,SourceLink source,String quote,long screen,int ticket) {
        Context c=page.getApplicationContext();
        NoteStore.IO.execute(()->{
            if(temporaryRound){Assistant.UI.post(()->page.located(source,null,screen,ticket));return;}
            SourceLink.Hit match=null;
            try {match=source.find(c,quote);}
            catch(Exception ignored) {}
            SourceLink.Hit result=match;
            Assistant.UI.post(()->page.located(source,result,screen,ticket));
        });
    }

    static void citations(Context context,String uid,java.util.function.Consumer<JSONArray> done){
        Context c=context.getApplicationContext();
        NoteStore.IO.execute(()->{
            JSONArray matches=new JSONArray();
            try{
                JSONArray rows=new NoteStore(c,true).load();
                int page=rows.length()>0?rows.getJSONObject(0).optInt("older"):0;
                while(true){
                    for(int i=rows.length()-1;i>=0;i--){
                        JSONObject row=rows.getJSONObject(i);
                        if(!row.optBoolean("answer") || !row.has("sources"))continue;
                        for(SourceLink link:SourceLink.parse(row.optString("sources"))){
                            if("voice".equals(link.kind) && uid.equals(link.uid)){
                                matches.put(row);
                                break;
                            }
                        }
                    }
                    if(page==0)break;
                    rows=NoteStore.speechPage(c,page--).load();
                }
                Assistant.UI.post(()->done.accept(matches));
            }catch(Exception e){Assistant.UI.post(()->done.accept(null));}
        });
    }

    static void load(Main page,long screen,long version) {
        Context c=page.getApplicationContext();
        NoteStore.IO.execute(()->{
            JSONArray items=new JSONArray();
            try {
                JSONArray saved=temporaryRound?new JSONArray():new NoteStore(c,true).load();
                int last=saved.length()>0?saved.getJSONObject(0).optInt("older"):0;
                int count=Math.min(requested,last);
                olderPages=last-count;
                for(int pageId=last-count+1;pageId<=last;pageId++){
                    JSONArray old=NoteStore.speechPage(c,pageId).load();
                    for(int i=0;i<old.length();i++)items.put(old.get(i));
                }
                for(int i=0;i<saved.length();i++)items.put(saved.get(i));
                for(int i=0;i<transientRows.length();i++) items.put(transientRows.get(i));
            } catch(Exception e) {failed(c);}
            Assistant.UI.post(()->page.present(screen,version,items));
        });
    }
}
