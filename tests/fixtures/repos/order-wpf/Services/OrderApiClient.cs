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
