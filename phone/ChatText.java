package top.xinmatrix.secretarylab;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.regex.Pattern;

/** Presentation only. Never changes the raw transcript, intent, or scheduled time. */
final class ChatText {
    private ChatText(){}
    private static final Pattern FILLER=Pattern.compile("[嗯唔呃\\s\\p{Z}，,。.!！?？…、；;~～—·]+");
    static boolean emptySpeech(String text){
        return text==null || text.isEmpty() || FILLER.matcher(text).matches();
    }

    private static String relative(long seconds){
        if(seconds%86400==0)return seconds/86400+"天后";
        if(seconds==1800)return "半小时后";
        long hours=seconds/3600, minutes=seconds/60%60, rest=seconds%60;
        return (hours==0?"":hours+"小时")+(minutes==0?"":minutes+"分钟")+
               (rest==0?"":rest+"秒")+"后";
    }
    private static String clock(ZonedDateTime due){
        int h=due.getHour(),m=due.getMinute();
        String period=h<6?"凌晨":h<12?"上午":h<13?"中午":h<18?"下午":"晚上";
        return period+(h==0?0:h>12?h-12:h)+"点"+(m==0?"":m==30?"半":(m<10?"零":"")+m+"分");
    }
    static String when(long at,long now,long interval,String repeat){
        if(repeat.isEmpty() && interval>0 && Math.abs((at-now)/1000-interval)<=15)
            return relative(interval);
        ZoneId zone=Schedule.zone(repeat);
        ZonedDateTime due=Instant.ofEpochMilli(at).atZone(zone);
        LocalDate day=due.toLocalDate(),today=Instant.ofEpochMilli(now).atZone(zone).toLocalDate();
        String prefix;
        switch(Schedule.kind(repeat)){
            case "weekly": prefix="每周"+"一二三四五六日".charAt(day.getDayOfWeek().getValue()-1);break;
            case "daily": prefix="每天";break;
            case "weekdays": prefix="周一到周五";break;
            case "cn_workday": prefix="每个工作日";break;
            default:
                long days=day.toEpochDay()-today.toEpochDay();
                prefix=days==0?"今天":days==1?"明天":days==2?"后天":
                    (day.getYear()==today.getYear()?"":day.getYear()+"年")+day.getMonthValue()+"月"+day.getDayOfMonth()+"日";
        }
        String area=zone.getRules().equals(ZoneId.systemDefault().getRules())?"":
                zone.getDisplayName(java.time.format.TextStyle.FULL,java.util.Locale.SIMPLIFIED_CHINESE);
        return prefix+area+clock(due);
    }

    static String scheduled(String title,long at,long now,long interval,String repeat,String level,
                            boolean conditional,boolean travel,boolean traffic){
        String time=when(at,now,interval,repeat);
        String what=title.trim().replaceFirst("^(?:到时)?提醒我[，,：:\\s]*","").replaceFirst("[。！!，,]+$","");
        if(what.isEmpty())what=title.trim();
        if(what.startsWith("买") && what.length()>1)what="去"+what;
        String start="alarm".equals(level)?"闹钟设好了，":"important".equals(level)?"重要提醒设好了，":"帮你设置好了，";
        String condition=conditional?"如果还没收到消息，":"";
        String prep=travel?(traffic?"已算上路况，":"已算上路程和准备时间，"):"";
        return start+prep+condition+time+"提醒你"+what+"。";
    }
}
