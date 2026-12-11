"""테스트용 가짜 repo 생성 스크립트 (CP949 파일 포함). `python tests/make_fixtures.py` 로 재생성."""
from pathlib import Path

ROOT = Path(__file__).parent / "fixtures" / "repos"

FILES: dict[str, tuple[str, str]] = {}


def add(path: str, text: str, enc: str = "utf-8") -> None:
    FILES[path] = (text.lstrip("\n"), enc)


# ---------------------------------------------------------------- order-api (java-inhouse)
add("order-api/src/main/java/com/company/order/dao/OrderDao.java", r'''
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
''')

add("order-api/src/main/java/com/company/order/service/OrderService.java", r'''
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
''')

# ---------------------------------------------------------------- order-svc (csharp-backend, CP949)
add("order-svc/Repositories/OrderHistoryRepository.cs", r'''
using System;
using System.Data;

// 주문 이력 조회 저장소 (이 파일은 CP949 인코딩)
namespace Company.Order.Repositories
{
    public class OrderHistoryRepository : RepositoryBase
    {
        public DataTable GetHistory(string orderNo, string fromDt, string status)
        {
            var sql = @"SELECT H.ORDER_NO, H.SEQ, H.STATUS, H.CHG_USER, H.CHG_DT
                          FROM TB_ORDER_HIST H
                         WHERE H.ORDER_NO = :orderNo ";
            if (!string.IsNullOrEmpty(fromDt))
                sql += " AND H.CHG_DT >= TO_DATE(:fromDt, 'YYYYMMDD') ";
            if (!string.IsNullOrEmpty(status))
            {
                sql += " AND H.STATUS = :status ";
            }
            sql += " ORDER BY H.SEQ DESC";
            Logger.Info($"이력 조회 orderNo={orderNo}");
            return Query(sql, new { orderNo, fromDt, status });
        }

        public DataTable GetStatusCodes()
        {
            const string sql = "SELECT CODE, CODE_NM FROM TB_COMM_CODE WHERE GRP_CD = 'ORD_STATUS'";
            return Query(sql);
        }
    }
}
''', enc="cp949")

add("order-svc/Controllers/OrderHistoryController.cs", r'''
using System.Web.Http;
using Company.Order.Repositories;

namespace Company.Order.Controllers
{
    [RoutePrefix("api/order")]
    public class OrderHistoryController : ApiController
    {
        private readonly OrderHistoryRepository _repo = new OrderHistoryRepository();

        [HttpGet]
        [Route("history")]
        public IHttpActionResult GetHistory(string orderNo, string fromDt = null, string status = null)
        {
            var table = _repo.GetHistory(orderNo, fromDt, status);
            return Ok(table);
        }
    }
}
''')

# ---------------------------------------------------------------- order-wpf (csharp-wpf)
add("order-wpf/Views/OrderHistoryWindow.xaml", r'''
<Window x:Class="Company.Order.Wpf.Views.OrderHistoryWindow"
        xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="주문 이력 조회" Height="450" Width="800">
    <Grid>
        <TextBox x:Name="txtOrderNo" Width="200" />
        <Button Content="조회" Click="BtnSearch_Click" />
        <DataGrid ItemsSource="{Binding Histories}" AutoGenerateColumns="False">
            <DataGrid.Columns>
                <DataGridTextColumn Header="상태" Binding="{Binding StatusName}" />
                <DataGridTextColumn Header="변경자" Binding="{Binding ChgUser}" />
                <DataGridTextColumn Header="변경일시" Binding="{Binding ChgDt}" />
            </DataGrid.Columns>
        </DataGrid>
    </Grid>
</Window>
''')

add("order-wpf/Views/OrderHistoryWindow.xaml.cs", r'''
using System.Windows;
using Company.Order.Wpf.Services;

namespace Company.Order.Wpf.Views
{
    public partial class OrderHistoryWindow : Window
    {
        private readonly OrderApiClient _api = new OrderApiClient();

        public OrderHistoryWindow()
        {
            InitializeComponent();
        }

        private async void BtnSearch_Click(object sender, RoutedEventArgs e)
        {
            var list = await _api.GetHistoryAsync(txtOrderNo.Text);
            DataContext = new { Histories = list };
        }
    }
}
''')

add("order-wpf/Services/OrderApiClient.cs", r'''
using System.Collections.Generic;
using System.Net.Http;
using System.Threading.Tasks;

namespace Company.Order.Wpf.Services
{
    public class OrderApiClient
    {
        private readonly HttpClient _http = new HttpClient();

        public async Task<List<OrderHistoryDto>> GetHistoryAsync(string orderNo)
        {
            var res = await _http.GetAsync($"/api/order/history?orderNo={orderNo}");
            res.EnsureSuccessStatusCode();
            return await res.Content.ReadAsAsync<List<OrderHistoryDto>>();
        }
    }

    public class OrderHistoryDto
    {
        public string StatusName { get; set; }
        public string ChgUser { get; set; }
        public string ChgDt { get; set; }
    }
}
''')

# ---------------------------------------------------------------- order-web (csharp-aspnet)
add("order-web/OrderSearch.aspx", r'''
<%@ Page Language="C#" AutoEventWireup="true" CodeBehind="OrderSearch.aspx.cs" Inherits="Company.Order.Web.OrderSearch" Title="주문 조회" %>
<html>
<body>
    <form id="form1" runat="server">
        <asp:DropDownList ID="ddlStatus" runat="server" />
        <asp:Button ID="btnSearch" runat="server" Text="조회" OnClick="btnSearch_Click" />
        <asp:GridView ID="gvOrders" runat="server" />
    </form>
</body>
</html>
''')

add("order-web/OrderSearch.aspx.cs", r'''
using System;
using System.Web.UI;

namespace Company.Order.Web
{
    public partial class OrderSearch : Page
    {
        protected void btnSearch_Click(object sender, EventArgs e)
        {
            string sql = "SELECT ORDER_NO, STATUS, ORDER_DT FROM TB_ORDER WHERE ORDER_DT >= TO_DATE(:fromDt, 'YYYYMMDD')";
            if (ddlStatus.SelectedValue != "")
                sql = sql + " AND STATUS = :status";
            gvOrders.DataSource = Db.Query(sql, new { fromDt = txtFrom.Text, status = ddlStatus.SelectedValue });
            gvOrders.DataBind();
        }
    }
}
''')

# ---------------------------------------------------------------- order-next (springboot)
add("order-next/src/main/java/com/company/order/next/OrderHistoryController.java", r'''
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
''')

add("order-next/src/main/java/com/company/order/next/OrderHistoryRepository.java", r'''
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
''')

# ---------------------------------------------------------------- order-vue (vue)
add("order-vue/src/views/OrderHistory.vue", r'''
<template>
  <div>
    <h2>주문 이력</h2>
    <table>
      <tr v-for="h in histories" :key="h.seq"><td>{{ h.status }}</td><td>{{ h.chgDt }}</td></tr>
    </table>
  </div>
</template>

<script>
import axios from 'axios';

export default {
  name: 'OrderHistory',
  data() {
    return { histories: [] };
  },
  methods: {
    async fetchHistory(orderNo) {
      const res = await axios.get(`/api/v2/orders/${orderNo}/history`);
      this.histories = res.data;
    },
  },
};
</script>
''')

add("order-vue/src/router/index.js", r'''
import OrderHistory from '../views/OrderHistory.vue';

export default [
  { path: '/order/history', name: 'orderHistory', component: OrderHistory },
];
''')


def main() -> None:
    for rel, (text, enc) in FILES.items():
        p = ROOT / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.replace("\n", "\r\n" if rel.endswith(".cs") else "\n").encode(enc))
    print(f"{len(FILES)} files -> {ROOT}")


if __name__ == "__main__":
    main()
