package top.xinmatrix.secretarylab;

import android.content.Context;
import android.widget.Toast;
import org.json.*;

/** Phone-only history. A small hot page and encrypted older pages. */
final class SpeechLog {
    // Disk pages are unchanged so existing encrypted history remains readable.
    static final int LIMIT=200;
    static final int INITIAL=100, STEP=20;
    static volatile long revision=1;
    private static JSONArray transientRows=new JSONArray();
    private static boolean warned,temporaryRound;

    // The same serial executor orders the wake boundary before its first transcript.
    // Boundaries stop late edits, never hide earlier rounds.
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
        write(context,answer,text,keep,key,"","","",null);
    }

    static void reading(Context context,String answer,boolean keep,String reading){
        write(context,true,answer,keep,null,"","",reading,null);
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
                if(answer && uid.matches("[a-f0-9]{32}"))row.put("reading",uid);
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

    // Updates travel with a later transcript on the same socket. They cannot
    // create messages, cross rounds, or replace a user-selected label.
    static void refineSpeakers(Context context,String session,int current,JSONArray updates,boolean keep){
        if(updates==null || updates.length()==0 || updates.length()>16 || current<=1 || session.isEmpty())return;
        java.util.Map<String,String> corrections=new java.util.HashMap<>();
        for(int i=0;i<updates.length();i++){
            JSONObject update=updates.optJSONObject(i);
            if(update==null)continue;
            int clip=update.optInt("clip_id");
            String label=update.optString("speaker");
            if(clip>0 && clip<current && (label.matches("self|guest_[A-H]") || SpeakerBook.person(label)))
                corrections.put(session+clip,label);
        }
        if(corrections.isEmpty())return;
        Context c=context.getApplicationContext();
        long screen=Assistant.screen;
        NoteStore.IO.execute(()->{
            try{
                if(!keep && (screen!=Assistant.screen || !Assistant.visible || !Assistant.unlocked(c)))return;
                NoteStore store=keep?new NoteStore(c,true):null;
                JSONArray rows=keep?store.load():transientRows;
                boolean changed=false;
                for(int i=rows.length()-1;i>=0 && !corrections.isEmpty();i--){
                    JSONObject row=rows.getJSONObject(i);
                    if(row.optBoolean("endOfRound"))break;
                    if(row.optBoolean("answer"))continue;
                    String label=corrections.remove(row.optString("caption"));
                    if(label!=null && !label.equals(row.optString("speaker"))){
                        // Keep the latest estimate separately for "恢复自动".
                        row.put("speaker",label);
                        changed=true;
                    }
                }
                if(changed){
                    if(keep)store.save(rows);
                    revision++;
                }
            }catch(Exception e){failed(c);}
        });
    }

    static boolean canMarkMine(JSONObject row){
        if(row==null || row.optBoolean("answer") || row.optString("caption").isEmpty()
                || row.has("speakerOverride") || !SpeakerBook.learned(row).isEmpty())return false;
        String tag=row.optString("speaker");
        return tag.equals("unknown") || tag.equals("short") || tag.equals("quiet")
                || tag.equals("different") || tag.startsWith("guest_");
    }

    // Only change selected, still-unresolved rows. Never feed a bulk edit
    // into the voice model, rewrite a transcript or cross a deleted page.
    static void markMine(Context context,java.util.Map<String,Long> targets){
        Context c=context.getApplicationContext();
        long screen=Assistant.screen;
        if(targets.isEmpty())return;
        NoteStore.IO.execute(()->{
            int saved=0;
            try{
                if(!Assistant.visible || !Assistant.unlocked(c) || screen!=Assistant.screen)return;
                NoteStore store=temporaryRound?null:new NoteStore(c,true);
                JSONArray rows=store==null?transientRows:store.load();
                int page=store!=null && rows.length()>0?rows.getJSONObject(0).optInt("older"):0;
                while(true){
                    int changed=0;
                    for(int n=rows.length()-1;n>=0;n--){
                        JSONObject row=rows.getJSONObject(n);
                        String key=row.optString("caption");
                        Long at=targets.get(key);
                        if(at==null || at.longValue()!=row.optLong("at"))continue;
                        targets.remove(key);
                        if(!canMarkMine(row))continue;
                        row.put("speakerOverride","我");
                        changed++;
                    }
                    if(changed>0){
                        if(store!=null)store.save(rows);
                        saved+=changed;
                    }
                    if(targets.isEmpty() || page<=0)break;
                    store=NoteStore.speechPage(c,page--);
                    rows=store.load();
                }
                final int count=saved;
                Assistant.UI.post(()->{
                    if(Assistant.visible && screen==Assistant.screen && Assistant.unlocked(c))
                        Toast.makeText(c,count==0?"发言人已更新，请重新核对":"已将 "+count+" 条改成我",Toast.LENGTH_SHORT).show();
                });
            }catch(Exception e){failed(c);}
            finally{if(saved>0)revision++;}
        });
    }

    static void setSpeaker(Context context,JSONObject target,String name){
        String key=target.optString("caption");
        if(key.isEmpty() || name.length()>16 || target.optBoolean("answer"))return;
        Context c=context.getApplicationContext();
        long screen=Assistant.screen;
        NoteStore.IO.execute(()->{
            try{
                if(!Assistant.visible || !Assistant.unlocked(c) || screen!=Assistant.screen)return;
                NoteStore store=temporaryRound?null:new NoteStore(c,true);
                JSONArray rows=store==null?transientRows:store.load();
                int page=store!=null && rows.length()>0?rows.getJSONObject(0).optInt("older"):0;
                // A message may have moved to an older page since the tap.
                while(true){
                    for(int i=rows.length()-1;i>=0;i--){
                        JSONObject row=rows.getJSONObject(i);
                        if(row.optBoolean("answer") || !key.equals(row.optString("caption"))
                                || target.optLong("at")!=row.optLong("at"))continue;
                        if(name.isEmpty())row.remove("speakerOverride");
                        else row.put("speakerOverride",name);
                        if(store!=null)store.save(rows);
                        revision++;
                        return;
                    }
                    if(page<=0)break;
                    store=NoteStore.speechPage(c,page--);
                    rows=store.load();
                }
                failed(c);
            }catch(Exception e){failed(c);}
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

    // One reader per visible screen, used only on NoteStore.IO. Moving the
    // cursor within an encrypted page doesn't decrypt the preceding pages again.
    static final class History {
        private long loaded=-1;
        private int next,remaining;
        private JSONArray head,items;
        private void reset(Context c,long version)throws Exception{
            SpeakerBook.load(c);
            JSONArray saved=temporaryRound?new JSONArray():new NoteStore(c,true).load();
            next=saved.length()>0?saved.getJSONObject(0).optInt("older"):0;
            head=new JSONArray();
            for(int i=0;i<saved.length();i++)head.put(saved.get(i));
            for(int i=0;i<transientRows.length();i++)head.put(transientRows.get(i));
            remaining=head.length();
            items=new JSONArray();
            loaded=version;
        }
        private void extend(Context c,int limit)throws Exception{
            java.util.ArrayList<JSONObject> older=new java.util.ArrayList<>();
            while(items.length()+older.size()<limit){
                if(remaining==0){
                    if(next==0)break;
                    head=NoteStore.speechPage(c,next--).load();
                    remaining=head.length();
                }
                if(remaining>0){
                    JSONObject row=head.getJSONObject(--remaining);
                    // Filter only the reading view, including older encrypted pages.
                    // Typed messages, replies and the original audio stay intact.
                    if(!row.optBoolean("answer") && (row.has("raw") || row.has("caption"))
                            && ChatText.emptySpeech(row.optString("text")))continue;
                    older.add(row);
                }
            }
            if(older.isEmpty())return;
            JSONArray expanded=new JSONArray();
            for(int i=older.size()-1;i>=0;i--)expanded.put(older.get(i));
            for(int i=0;i<items.length();i++)expanded.put(items.get(i));
            items=expanded;
        }
        void load(Main page,long screen,long version,int limit){
            Context c=page.getApplicationContext();
            NoteStore.IO.execute(()->{
                try{
                    if(loaded!=version || items.length()>limit)reset(c,version);
                    extend(c,limit);
                    JSONArray snapshot=items;
                    boolean more=remaining>0 || next>0;
                    Assistant.UI.post(()->page.present(screen,version,snapshot,more));
                }catch(Exception e){
                    loaded=-1;
                    failed(c);
                    Assistant.UI.post(()->page.historyFailed(screen,version));
                }
            });
        }
    }
}
