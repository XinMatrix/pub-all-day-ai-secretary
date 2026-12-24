package top.xinmatrix.secretarylab;

import org.json.*;

// Run in Android Runtime with the app classes and the platform org.json.
public final class MemoriesTest {
    static JSONObject row(String kind,String subject,String field,String value) throws Exception {
        JSONObject fact=new JSONObject().put("kind",kind).put("subject",subject)
            .put("field",field).put("value",value);
        return new JSONObject().put("text",subject+field+value).put("fact",fact);
    }
    public static void main(String[] args) throws Exception {
        if (android.os.Looper.getMainLooper()==null) android.os.Looper.prepareMainLooper();
        JSONObject old=row("place","三脚架","收纳地点","壁柜");
        JSONObject now=row("place","三脚架","目前位置","摄影棚");
        JSONObject other=row("place","反光板","地点","壁柜");
        JSONArray data=new JSONArray().put(old).put(other);
        if (Memories.latest(data,now.getJSONObject("fact"))!=0) throw new AssertionError();
        Memories.markPrevious(data,now.getJSONObject("fact"));
        data.put(now);
        if (!old.optBoolean("previous") || other.optBoolean("previous") ||
                Memories.find(data,new String[]{"三脚架","壁柜"})!=now) throw new AssertionError();
        for (boolean reversed:new boolean[]{false,true}) {
            JSONObject person=row("person",reversed?"导师":"清岚","关系",reversed?"清岚":"导师");
            JSONObject preference=row("preference","清岚","配色","青色");
            JSONObject unrelated=row("preference","白露","配色","白色");
            JSONArray people=new JSONArray().put(person).put(preference).put(unrelated);
            if (Memories.find(people,new String[]{"导师","配色"})!=preference ||
                Memories.find(people,new String[]{"导师"})!=person) throw new AssertionError();
        }
        System.out.println("Memory update and both relationship directions passed");
    }
}
