package top.xinmatrix.secretarylab;

public final class RecallTest {
    public static void main(String[] args) {
        String[] words={"铜版纸","B4"};
        if (Recall.score("Ｂ４ 的铜版纸",new String[0],words)!=12 ||
            Recall.score("临时说明",new String[]{"铜版纸"},words)!=8 ||
            Recall.score("无关文字",new String[0],words)!=0 ||
            Recall.score("内容",new String[0],new String[]{" "})!=0 ||
            !Recall.key("a B ４").equals("ab4")) throw new AssertionError();
        System.out.println("Recall match, normalization, ranking and miss OK");
    }
}
