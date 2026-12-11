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
