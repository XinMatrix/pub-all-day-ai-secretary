package top.xinmatrix.secretarylab;

/** S13: the phone receipt hash must match action_audit.AuditLog.ticket_hash. */
public class TaskReceiptTest {
    public static void main(String[] args) throws Exception {
        // Reference: sha256("a"*48)[:16] computed independently with Python hashlib.
        String ticket = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        String expected = "97daac0ee9998dfc";
        String got = Tasks.receipt(ticket);
        if (!expected.equals(got)) throw new AssertionError("receipt " + got + " != " + expected);
        if (!"".equals(Tasks.receipt("")) && expected.equals(Tasks.receipt(""))) throw new AssertionError("empty ticket");
        if ("97daac0ee9998dfc".equals(Tasks.receipt("b" + ticket.substring(1)))) throw new AssertionError("ticket not hashed");
        System.out.println("Task receipt hash matches audit ticket_hash OK");
    }
}
