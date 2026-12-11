package com.company.order.dao;

import com.company.fw.dao.BaseDao;
import com.company.fw.log.FwLogger;
import java.util.List;
import java.util.Map;

public class OrderDao extends BaseDao {
    private static final FwLogger log = FwLogger.getLogger(OrderDao.class);

    public Map<String, Object> selectOrder(String orderNo) {
        String sql = "SELECT O.ORDER_NO, O.STATUS, O.CUST_ID, O.ORDER_DT "
                   + "  FROM TB_ORDER O "
                   + " WHERE O.ORDER_NO = :orderNo";
        return queryForMap(sql, param("orderNo", orderNo));
    }

    public List<Map<String, Object>> selectOrderList(String status, String fromDt, String custId) {
        StringBuilder sb = new StringBuilder();
        sb.append("SELECT O.ORDER_NO, O.STATUS, C.CUST_NM ");
        sb.append("  FROM TB_ORDER O JOIN TB_CUSTOMER C ON C.CUST_ID = O.CUST_ID ");
        sb.append(" WHERE 1=1 ");
        if (status != null && !status.isEmpty()) {
            sb.append(" AND O.STATUS = :status ");
        }
        if (fromDt != null) {
            sb.append(" AND O.ORDER_DT >= TO_DATE(:fromDt, 'YYYYMMDD') ");
        }
        if (custId != null) {
            sb.append(" AND O.CUST_ID = '" + custId + "' ");
        }
        sb.append(" ORDER BY O.ORDER_DT DESC");
        return queryForList(sb.toString(), params("status", status, "fromDt", fromDt));
    }

    public int updateStatus(String orderNo, String status) {
        String sql = "UPDATE TB_ORDER SET STATUS = :status, UPD_DT = SYSDATE WHERE ORDER_NO = :orderNo";
        int cnt = update(sql, params("status", status, "orderNo", orderNo));
        if (cnt == 0) {
            log.error("주문 상태 변경 실패. orderNo=" + orderNo + ", status=" + status);
        }
        return cnt;
    }

    public int insertHistory(String orderNo, String status, String userId) {
        String sql = "INSERT INTO TB_ORDER_HIST (ORDER_NO, SEQ, STATUS, CHG_USER, CHG_DT) "
                   + "VALUES (:orderNo, SQ_ORDER_HIST.NEXTVAL, :status, :userId, SYSDATE)";
        return update(sql, params("orderNo", orderNo, "status", status, "userId", userId));
    }
}
