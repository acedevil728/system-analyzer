package com.company.order.service;

import com.company.fw.annotation.FwService;
import com.company.fw.exception.FwException;
import com.company.fw.log.FwLogger;
import com.company.order.dao.OrderDao;
import java.util.Map;

public class OrderService {
    private static final FwLogger log = FwLogger.getLogger(OrderService.class);
    private final OrderDao orderDao = new OrderDao();

    @FwService("ORD.changeStatus")
    public void changeStatus(String orderNo, String status, String userId) {
        log.info("changeStatus start orderNo={}", orderNo);
        Map<String, Object> order = orderDao.selectOrder(orderNo);
        if (order == null) {
            throw new FwException("주문이 존재하지 않습니다: " + orderNo);
        }
        if ("90".equals(order.get("STATUS"))) {
            log.warn("취소된 주문은 상태를 변경할 수 없습니다. orderNo={}", orderNo);
            return;
        }
        orderDao.updateStatus(orderNo, status);
        orderDao.insertHistory(orderNo, status, userId);
    }

    @FwService("ORD.getOrderList")
    public Object getOrderList(String status, String fromDt) {
        return orderDao.selectOrderList(status, fromDt, null);
    }
}
