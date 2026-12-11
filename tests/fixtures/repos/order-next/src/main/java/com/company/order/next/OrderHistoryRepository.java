package com.company.order.next;

import java.util.List;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
public class OrderHistoryRepository {
    private final JdbcTemplate jdbcTemplate;

    public OrderHistoryRepository(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    public List<OrderHistory> findHistory(String orderNo) {
        String sql = """
            SELECT ORDER_NO, SEQ, STATUS, CHG_DT
              FROM TB_ORDER_HIST
             WHERE ORDER_NO = ?
             ORDER BY SEQ DESC
            """;
        return jdbcTemplate.query(sql, OrderHistory.MAPPER, orderNo);
    }
}
