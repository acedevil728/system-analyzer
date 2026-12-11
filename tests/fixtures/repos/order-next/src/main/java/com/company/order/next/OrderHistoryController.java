package com.company.order.next;

import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/v2/orders")
public class OrderHistoryController {
    private static final Logger log = LoggerFactory.getLogger(OrderHistoryController.class);
    private final OrderHistoryRepository repository;

    public OrderHistoryController(OrderHistoryRepository repository) {
        this.repository = repository;
    }

    @GetMapping("/{orderNo}/history")
    public List<OrderHistory> history(@PathVariable String orderNo) {
        log.debug("history orderNo={}", orderNo);
        return repository.findHistory(orderNo);
    }
}
