package top.xinmatrix.secretarylab;

import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.Locale;

/** Compact bubble timestamps. Compare local calendar dates, not elapsed hours. */
final class ChatTime {
    private static final DateTimeFormatter CLOCK=DateTimeFormatter.ofPattern("HH:mm",Locale.CHINA);

    static String format(long millis,LocalDate today,ZoneId zone){
        LocalDateTime time=Instant.ofEpochMilli(millis).atZone(zone).toLocalDateTime();
        LocalDate day=time.toLocalDate();
        String clock=time.format(CLOCK);
        if(day.equals(today))return clock;
        String value=day.getDayOfMonth()+"号 "+clock;
        if(day.getYear()==today.getYear() && day.getMonth()==today.getMonth())return value;
        value=day.getMonthValue()+"月"+value;
        return day.getYear()==today.getYear()?value:day.getYear()+"年"+value;
    }
}
