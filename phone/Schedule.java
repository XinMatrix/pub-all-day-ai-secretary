package top.xinmatrix.secretarylab;

import java.util.Calendar;

final class Schedule {
    static String label(String rule) {
        switch(rule) {
            case "daily": return "每天";
            case "weekdays": return "周一到周五";
            case "weekly": return "每周";
            default: return "已设置";
        }
    }

    static long first(long at,String rule) {
        if (rule.isEmpty() || rule.equals("daily") || rule.equals("weekly")) return at;
        if (!rule.equals("weekdays")) throw new IllegalArgumentException();
        Calendar time=Calendar.getInstance();
        time.setTimeInMillis(at);
        while (time.get(Calendar.DAY_OF_WEEK)==Calendar.SATURDAY || time.get(Calendar.DAY_OF_WEEK)==Calendar.SUNDAY)
            time.add(Calendar.DAY_OF_YEAR,1);
        return time.getTimeInMillis();
    }

    static long next(long at,long now,String rule) {
        if (rule.isEmpty()) return 0;
        Calendar time=Calendar.getInstance();
        time.setTimeInMillis(at);
        int days=rule.equals("weekly")?7:1;
        long past=Math.max(0,(now-at)/86400000L);
        if (past>14) time.add(Calendar.DAY_OF_YEAR,(int)((past/days-1)*days));
        do { time.add(Calendar.DAY_OF_YEAR,days); }
        while (time.getTimeInMillis()<=now);
        return first(time.getTimeInMillis(),rule);
    }
}
