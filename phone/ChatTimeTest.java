package top.xinmatrix.secretarylab;

import java.time.LocalDate;
import java.time.ZoneId;

public final class ChatTimeTest {
    private static void expect(long at,LocalDate now,ZoneId zone,String expected){
        String result=ChatTime.format(at,now,zone);
        if(!result.equals(expected))throw new AssertionError(result+" != "+expected);
    }

    public static void main(String[] args){
        ZoneId local=ZoneId.of("Asia/Shanghai");
        LocalDate day=LocalDate.of(2026,12,27);
        long at=day.atTime(13,55,49).atZone(local).toInstant().toEpochMilli();
        expect(at,day,local,"13:55");
        expect(at,day.plusDays(1),local,"27号 13:55");
        expect(at,day.plusDays(3),local,"27号 13:55");
        expect(at,day.plusYears(1),local,"2026年12月27号 13:55");
        expect(at,day.plusDays(5),local,"2026年12月27号 13:55");
        expect(day.minusMonths(1).atTime(13,55).atZone(local).toInstant().toEpochMilli(),
               day,local,"11月27号 13:55");
        long midnight=day.atStartOfDay(local).toInstant().toEpochMilli();
        expect(midnight,day,local,"00:00");
        expect(midnight-1,day,local,"26号 23:59");
        expect(midnight,day,ZoneId.of("UTC"),"26号 16:00");
        LocalDate march=LocalDate.of(2024,3,1);
        expect(march.atStartOfDay(local).toInstant().toEpochMilli()-1,march,local,"2月29号 23:59");
        LocalDate dst=LocalDate.of(2026,11,1);
        ZoneId ny=ZoneId.of("America/New_York");
        expect(dst.atStartOfDay(ny).toInstant().toEpochMilli(),dst,ny,"00:00");
        System.out.println("11 chat timestamp checks passed");
    }
}
