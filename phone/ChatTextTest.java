package top.xinmatrix.secretarylab;

import java.time.ZonedDateTime;
import java.util.TimeZone;

public final class ChatTextTest {
    private static void expect(String actual,String expected){
        if(!expected.equals(actual))throw new AssertionError(actual+" != "+expected);
    }
    public static void main(String[] args){
        TimeZone.setDefault(TimeZone.getTimeZone("Asia/Shanghai"));
        long now=ZonedDateTime.parse("2026-12-27T17:35:19+08:00").toInstant().toEpochMilli();
        long at=now+600000;
        for(String t:new String[]{"嗯","嗯嗯嗯。"," 嗯，嗯……","呃、唔！","。","　","嗯~嗯"})
            if(!ChatText.emptySpeech(t))throw new AssertionError("visible "+t);
        for(String t:new String[]{"好","不","明天","嗯，明天提醒我","嗯，是的","嗯哼","去买东西","他说“嗯”","「嗯」","10"})
            if(ChatText.emptySpeech(t))throw new AssertionError("hidden "+t);
        expect(ChatText.scheduled("去买东西",at,now+1450,600,"","normal",false,false,false),
                "帮你设置好了，10分钟后提醒你去买东西。");
        expect(ChatText.scheduled("买牛奶。",at,now,600,"","normal",false,false,false),
                "帮你设置好了，10分钟后提醒你去买牛奶。");
        expect(ChatText.when(at,now,0,""),"今天下午5点45分");
        expect(ChatText.when(at+86400000L,now,0,""),"明天下午5点45分");
        expect(ChatText.when(at,now,0,"weekly"),"每周日下午5点45分");
        expect(ChatText.when(at,now,600,"daily"),"每天下午5点45分");
        expect(ChatText.when(at,now+200000L,600,""),"今天下午5点45分");
        expect(ChatText.when(now+5400000,now,5400,""),"1小时30分钟后");
        expect(ChatText.when(now+30000,now,30,""),"30秒后");
        expect(ChatText.scheduled("起床",at,now,600,"","alarm",false,false,false),
                "闹钟设好了，10分钟后提醒你起床。");
        expect(ChatText.scheduled("回电话",at,now,600,"","important",true,false,false),
                "重要提醒设好了，如果还没收到消息，10分钟后提醒你回电话。");
        System.out.println("PASS caption filtering and natural reminder confirmations");
    }
}
