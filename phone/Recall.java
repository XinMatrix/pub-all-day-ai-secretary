package top.xinmatrix.secretarylab;

import java.text.Normalizer;
import java.util.Locale;

/** Content matching only. The model supplies query concepts, never the notebook. */
final class Recall {
    static String key(String raw) {
        String value=Normalizer.normalize(raw,Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
        StringBuilder text=new StringBuilder();
        for (int i=0;i<value.length();) {
            int cp=value.codePointAt(i);
            if (!Character.isWhitespace(cp) && !Character.isSpaceChar(cp)) text.appendCodePoint(cp);
            i+=Character.charCount(cp);
        }
        return text.toString();
    }

    static int score(String body,String[] tags,String[] terms) {
        int score=0;
        String value=key(body);
        for (String word : terms) {
            String term=key(word);
            if (term.isEmpty()) continue;
            int weight=value.contains(term) ? 6 : 0;
            for (String tag : tags) if (key(tag).equals(term)) weight=Math.max(8,weight);
            score+=weight;
        }
        return score;
    }
}
