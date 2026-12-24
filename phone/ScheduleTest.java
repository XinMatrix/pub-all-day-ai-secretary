package top.xinmatrix.secretarylab;

import java.util.Calendar;
import java.util.TimeZone;

public class ScheduleTest {
    static long at(int day) {
        Calendar t=Calendar.getInstance();
        t.clear();
        t.set(2026,Calendar.MARCH,day,9,30);
        return t.getTimeInMillis();
    }
    public static void main(String[] args) {
        TimeZone.setDefault(TimeZone.getTimeZone("America/New_York"));
        if (Schedule.next(at(7),at(7),"daily")!=at(8)
            || Schedule.next(at(6),at(6),"weekdays")!=at(9)
            || Schedule.next(at(4),at(20),"weekly")!=at(25)
            || Schedule.next(at(1),at(25),"daily")!=at(26)
            || Schedule.first(at(8),"weekdays")!=at(9)
            || Schedule.next(at(8),at(8),"")!=0) throw new AssertionError();
        System.out.println("Scheduling: weekdays, weekly, missed cycles, DST and one-shot OK");
    }
}
