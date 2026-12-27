package top.xinmatrix.secretarylab;

import android.content.Context;
import java.time.*;
import java.util.ArrayList;
import java.util.regex.*;
import org.json.*;

/** Interpret only local, typed references. Never execute arbitrary text or URLs. */
final class SourceLink {
    private static final Pattern LOCAL=Pattern.compile(
        "\\[(voice|memory|diary|task)/([^\\]\\s@]+)(?:@(\\d+))?\\s*[· ]?\\s*(\\d{4}-\\d\\d-\\d\\d)[ T](\\d\\d:\\d\\d:\\d\\d)([^\\]\\n]*)\\]");
    final String kind,uid,day,time,suffix;
    final int version;
    final long at;

    private SourceLink(Matcher m){
        kind=m.group(1);
        day=m.group(4);
        time=m.group(5);
        suffix=m.group(6).trim();
        version=m.group(3)==null?1:Integer.parseInt(m.group(3));
        at=LocalDateTime.parse(day+"T"+time).atZone(ZoneId.systemDefault()).toInstant().toEpochMilli();
        String id=m.group(2);
        if(kind.equals("voice")){
            id=id.replaceFirst("^voice-(?:"+day.replace("-","")+"-)?","");
            if(!id.matches("[a-f0-9]{16}"))throw new IllegalArgumentException();
        }else if(kind.equals("memory")){
            id=id.replaceFirst("^memory-","");
            if(!id.matches("[a-f0-9]{32}"))throw new IllegalArgumentException();
        }
        uid=id;
    }

    static ArrayList<SourceLink> parse(String text){
        ArrayList<SourceLink> list=new ArrayList<>();
        Matcher m=LOCAL.matcher(text);
        while(m.find()){
            try{list.add(new SourceLink(m));}
            catch(IllegalArgumentException | DateTimeException ignored){}
        }
        return list;
    }

    static String clean(String text){
        return text.replaceAll("\\[(?:voice|memory|diary|task)/[^\\]\\n]*(?:\\]|$)","").trim();
    }

    String title(){
        String label="voice".equals(kind)?"语音原话":"memory".equals(kind)?"电脑记忆":
            "diary".equals(kind)?"语音日记":"提醒";
        return label+"  ·  "+day+"  "+time+(suffix.isEmpty()?"":"  "+suffix);
    }

    private static String normalize(String value){
        return value.replaceAll("[\\p{P}\\s\\p{Z}]","");
    }

    static final class Hit {
        final String caption;
        final int depth;
        Hit(String key,int depth){this.caption=key;this.depth=depth;}
    }

    // Run on the encrypted store's serial executor. An ambiguous legacy quote
    // must resolve via the diary's exact ID instead of an approximate scroll.
    Hit find(Context c,String quote)throws Exception {
        String fragment=normalize(quote);
        JSONArray items=new NoteStore(c,true).load();
        int last=items.length()>0?items.getJSONObject(0).optInt("older"):0;
        Hit older=null;
        boolean ambiguous=false;
        int depth=0;
        for(int pages=0;;pages++){
            for(int i=items.length()-1;i>=0;i--){
                depth++;
                JSONObject row=items.getJSONObject(i);
                String key=row.optString("caption");
                if(row.optBoolean("answer") || key.isEmpty()) continue;
                if(uid.equals(row.optString("sourceUid")))return new Hit(key,depth);
                if(row.has("sourceUid") || fragment.length()<4 || Math.abs(row.optLong("at")-at)>45000)continue;
                String text=normalize(row.optString("text"));
                if(text.length()>=4 && (text.contains(fragment)||fragment.contains(text))){
                    ambiguous=older!=null;
                    older=new Hit(key,depth);
                }
            }
            if(pages>=last)break;
            items=NoteStore.speechPage(c,last-pages).load();
        }
        return ambiguous?null:older;
    }
}
