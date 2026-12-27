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
    private static final DateTimeFormatter DAY=DateTimeFormatter.ofPattern("dd  HH:mm",Locale.CHINA);
    private static final DateTimeFormatter MONTH_DAY=DateTimeFormatter.ofPattern("MM-dd  HH:mm",Locale.CHINA);
    private static final DateTimeFormatter FULL=DateTimeFormatter.ofPattern("yyyy-MM-dd  HH:mm",Locale.CHINA);

    static String format(long millis,LocalDate today,ZoneId zone){
        LocalDateTime time=Instant.ofEpochMilli(millis).atZone(zone).toLocalDateTime();
        LocalDate day=time.toLocalDate();
        if(day.equals(today))return time.format(CLOCK);
        if(day.getYear()!=today.getYear())return time.format(FULL);
        return time.format(day.getMonth()==today.getMonth()?DAY:MONTH_DAY);
    }
}
