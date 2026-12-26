package top.xinmatrix.secretarylab;

import org.json.*;
import java.util.*;

/** Local view of the newest explicit fact in each slot. Never destructively merge notes. */
final class Memories {
    static String slot(JSONObject fact) {
        if (fact==null) return "";
        String kind=fact.optString("kind");
        // A movable object has one current location, regardless of the model's field label.
        String field="place".equals(kind) ? "" : Recall.key(fact.optString("field"));
        if ("preference".equals(kind)) {
            String bare=field.replaceFirst("^(?:最)?(?:喜欢|喜爱|偏好|爱好)(?:的)?","")
                             .replaceFirst("(?:偏好|喜好)$","");
            if (!bare.isEmpty()) field=bare;
        }
        return kind+"\n"+Recall.key(fact.optString("subject"))+"\n"+field;
    }

    static boolean sameValue(JSONObject a,JSONObject b) {
        return Recall.key(a.optString("value")).equals(Recall.key(b.optString("value")));
    }

    static int latest(JSONArray notes,JSONObject fact) {
        String target=slot(fact);
        for (int i=notes.length()-1;i>=0;i--) {
            if (!notes.optJSONObject(i).optBoolean("previous") && slot(notes.optJSONObject(i).optJSONObject("fact")).equals(target)) return i;
        }
        return -1;
    }

    static JSONObject find(JSONArray notes,String[] terms) throws Exception {
        Set<String> slots=new HashSet<>(),related=new HashSet<>();
        List<JSONObject> current=new ArrayList<>();
        for (int i=notes.length()-1;i>=0;i--) {
            JSONObject row=notes.getJSONObject(i);
            if (row.optBoolean("previous")) continue;
            JSONObject fact=row.optJSONObject("fact");
            if (fact!=null && !slots.add(slot(fact))) continue;
            current.add(row);
            if (fact==null || !"person".equals(fact.optString("kind"))) continue;
            for (String word:terms) {
                String key=Recall.key(word);
                if (key.isEmpty()) continue;
                if (key.equals(Recall.key(fact.getString("field"))) ||
                    key.equals(Recall.key(fact.getString("subject"))))
                    related.add(Recall.key(fact.getString("value")));
                if (key.equals(Recall.key(fact.getString("value"))))
                    related.add(Recall.key(fact.getString("subject")));
            }
        }
        JSONObject match=null;
        int best=0;
        for (JSONObject row:current) {
            JSONObject fact=row.optJSONObject("fact");
            int score=Recall.score(row.getString("text"),Assistant.words(row.optJSONArray("tags")),terms);
            if (fact!=null) {
                String subject=Recall.key(fact.getString("subject"));
                String field=Recall.key(fact.getString("field"));
                for (String word:terms) {
                    String key=Recall.key(word);
                    if (!key.isEmpty() && (key.equals(subject) || key.equals(field))) score+=3;
                }
                if (score>0 && !"person".equals(fact.optString("kind")) && related.contains(subject)) score+=10;
            }
            if (score>best) {match=row;best=score;}
        }
        return match;
    }

    static void markPrevious(JSONArray notes,JSONObject fact) throws JSONException {
        String target=slot(fact);
        if (target.isEmpty()) return;
        for (int i=0;i<notes.length();i++) {
            JSONObject row=notes.getJSONObject(i);
            if (target.equals(slot(row.optJSONObject("fact")))) row.put("previous",true);
        }
    }
}
