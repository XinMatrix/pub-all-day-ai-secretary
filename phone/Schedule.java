package top.xinmatrix.secretarylab;

import java.time.*;
import java.util.*;

final class Schedule {
    // Published State Council calendars. No inferred holidays for other years.
    private static final Set<LocalDate> REST=new HashSet<>(),WORK=new HashSet<>();
    static {
        for(String range:("20260101:3 20260215:9 20260404:3 20260501:5 20260619:3 20260925:3 20261001:7 "+
                         "20270101:3 20270205:9 20270403:3 20270501:5 20270609:1 20270915:1 20271001:7").split(" ")){
            LocalDate day=LocalDate.parse(range.substring(0,8),java.time.format.DateTimeFormatter.BASIC_ISO_DATE);
            for(int i=0;i<Integer.parseInt(range.substring(9));i++)REST.add(day.plusDays(i));
        }
        for(String d:"20260104 20260214 20260228 20260509 20260920 20261010 20270131 20270214 20270508 20270926 20271009".split(" "))
            WORK.add(LocalDate.parse(d,java.time.format.DateTimeFormatter.BASIC_ISO_DATE));
    }
    static String kind(String rule){return rule.split("\\|",-1)[0];}
    static String label(String rule) {
        switch(kind(rule)) {
            case "daily": return "每天";
            case "weekdays": return "周一到周五";
            case "cn_workday": return "中国工作日（调休表至2027年）";
            case "weekly": return "每周";
            default: return "已设置";
        }
    }
    static ZoneId zone(String rule){
        String[] p=rule.split("\\|",-1);
        return p.length>1 && !p[1].isEmpty() && !"local".equals(p[1])?ZoneId.of(p[1]):ZoneId.systemDefault();
    }
    static long first(long at,String rule){return valid(at,at-1,rule);}
    static long next(long at,long now,String rule){return rule.isEmpty()?0:valid(at,now,rule);}
    static long valid(long at,long after,String rule){
        if(rule.isEmpty())return at;
        String[] parts=rule.split("\\|",-1);
        Set<String> skip=new HashSet<>();
        if(parts.length==3)skip.addAll(Arrays.asList(parts[2].split(",")));
        if(!parts[0].matches("daily|weekdays|weekly|cn_workday"))throw new IllegalArgumentException();
        ZoneId zone=zone(rule);
        ZonedDateTime anchor=Instant.ofEpochMilli(at).atZone(zone);
        LocalDate day=anchor.toLocalDate();
        int step="weekly".equals(parts[0])?7:1;
        long past=Instant.ofEpochMilli(after).atZone(zone).toLocalDate().toEpochDay()-day.toEpochDay();
        day=day.plusDays(Math.max(0,past/step)*step);
        for(int i=0;i<400;i++,day=day.plusDays(step)){
            boolean weekday=day.getDayOfWeek().getValue()<=5;
            if(skip.contains(day.toString()))continue;
            if("weekdays".equals(parts[0]) && !weekday)continue;
            if("cn_workday".equals(parts[0]) && (REST.contains(day) || !weekday && !WORK.contains(day)))continue;
            long value=day.equals(anchor.toLocalDate())?at:day.atTime(anchor.toLocalTime()).atZone(zone).toInstant().toEpochMilli();
            if(value>after)return value;
        }
        throw new IllegalArgumentException("No eligible date");
    }
}
